"""Boundary adapters between ``anthroforge-v2/species-mesh-lab`` and Core.

Isolates all cross-boundary conversions in one module (APP_BLUEPRINT §2.6):

* **Coordinate frame**: converts mesh-lab Z-up (``+X`` right, ``+Y`` front,
  ``+Z`` up) into canonical Core metres, Y-up, Z-forward (``(-x, z, y)``,
  proper rotation with ``det = +1`` preserving outward winding).
* **Anatomy rig & manifest**: maps single-member mesh-lab anatomy modules
  (``GenBase``, ``GenSac``, ``Gen01_01..Gen01_05``) to the canonical Core
  ``anthroforge.part`` contract (``Pelvis``, ``GenBase``, ``GenScrot``,
  ``Gen01..Gen04``), rejects multi-member variants until the 36-bone rig
  contract supports extra chains, and keeps adult-only anatomy disabled
  by default unless explicitly enabled by the caller.
* **Species coat / surface**: resolves every ``species_profiles.v1.json``
  coat label to either a valid :class:`core.fur.FurLibrary` profile ID or
  an explicit non-fur surface type (``scales``, ``feathers``).
"""

from __future__ import annotations

import json
import math
import re
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .anatomy import (
    BODY_PLANS,
    GENITAL_CHAIN,
    GENITAL_MORPH_CHANNELS,
    GENITAL_SOCKET,
    PART_FORMAT,
    PART_VERSION,
    validate_part_manifest,
)
from .errors import AnthroForgeError
from .fur import FurLibrary

MESH_LAB_AXES: dict[str, str] = {
    "x": "character right",
    "y": "front",
    "z": "up",
}

CANONICAL_AXES: dict[str, str] = {
    "x": "character left",
    "y": "up",
    "z": "front",
}

CANONICAL_GENITAL_BONES: tuple[str, ...] = (
    "Pelvis",
    "GenBase",
    "GenScrot",
    "Gen01",
    "Gen02",
    "Gen03",
    "Gen04",
)

# Single-member mesh-lab rig -> canonical 36-bone contract rig.
MESH_LAB_SINGLE_MEMBER_BONE_MAP: dict[str, str] = {
    "Pelvis": "Pelvis",
    "GenBase": "GenBase",
    "GenSac": "GenScrot",
    "Gen01_01": "Gen01",
    "Gen01_02": "Gen02",
    "Gen01_03": "Gen03",
    "Gen01_04": "Gen04",
    "Gen01_05": "Gen04",
}

_INDEXED_GEN_BONE_RE = re.compile(r"^Gen(\d{2})_(\d{2})$")

# Mesh-lab species surface.coat -> (surface_type, canonical FurLibrary profile ID or None)
COAT_SURFACE_MAP: dict[str, tuple[str, str | None]] = {
    "short_double": ("fur", "species.wolf.coat"),
    "short_velvet": ("fur", "species.lion.coat"),
    "short_coat": ("fur", "species.clydesdale.coat"),
    "scales": ("scales", None),
    "feathered_body": ("feathers", None),
}

# Optional species-id overrides (all 6 mesh-lab profiles resolve unambiguously)
SPECIES_FUR_OVERRIDES: dict[str, tuple[str, str | None]] = {
    "species.canid.wolf": ("fur", "species.wolf.coat"),
    "species.feline.big_cat": ("fur", "species.lion.coat"),
    "species.equine.horse": ("fur", "species.clydesdale.coat"),
    "species.draconic.drake": ("scales", None),
    "species.avian.gryphon": ("feathers", None),
    "species.serpentine.naga": ("scales", None),
}

DEFAULT_PART_IDS: dict[str, str] = {
    "adult_quad_canid": "anatomy.genital.canid.v1",
    "adult_feline_modular": "anatomy.genital.feline.v1",
    "adult_equine_modular": "anatomy.genital.equine.v1",
    "adult_draconic_modular": "anatomy.genital.draconic.v1",
    "adult_avian_cloacal": "anatomy.genital.avian.v1",
    "adult_serpentine_modular": "anatomy.genital.serpentine.v1",
}

ANATOMY_INSTANCE_FORMAT = "anthroforge.anatomy-instance"
ANATOMY_INSTANCE_VERSION = 1


class MeshLabAdapterError(AnthroForgeError, ValueError):
    """Raised when a species-mesh-lab asset or profile cannot be adapted."""


# ---------------------------------------------------------------------------
# 1. Single-boundary coordinate conversion (Z-up -> Y-up, Z-forward)
# ---------------------------------------------------------------------------

def mesh_lab_to_canonical_xyz(coords: Any) -> np.ndarray:
    """Convert mesh-lab Z-up coordinates (``+X`` right, ``+Y`` front, ``+Z`` up)
    into canonical Core coordinates (metres, ``+X`` left, ``+Y`` up, ``+Z`` front).

    Uses the proper rotation ``(x, y, z) -> (-x, z, y)`` (determinant ``+1``),
    so outward triangle winding and positive signed volume are preserved.
    """
    arr = np.asarray(coords, dtype=np.float64)
    if arr.ndim == 1:
        if arr.shape != (3,):
            raise MeshLabAdapterError(f"expected 3D coordinate vector, got shape {arr.shape}")
        if not np.isfinite(arr).all():
            raise MeshLabAdapterError("coordinate vector contains non-finite values")
        return np.array([-arr[0], arr[2], arr[1]], dtype=np.float64)
    if arr.ndim == 2 and arr.shape[1] == 3:
        if not np.isfinite(arr).all():
            raise MeshLabAdapterError("coordinate array contains non-finite values")
        out = np.empty_like(arr)
        out[:, 0] = -arr[:, 0]
        out[:, 1] = arr[:, 2]
        out[:, 2] = arr[:, 1]
        return out
    raise MeshLabAdapterError(f"expected shape (3,) or (N, 3), got {arr.shape}")


def _convert_offset_dict(offset: dict[str, Any]) -> dict[str, float]:
    vec = mesh_lab_to_canonical_xyz([
        float(offset.get("x", 0.0)),
        float(offset.get("y", 0.0)),
        float(offset.get("z", 0.0)),
    ])
    return {"x": float(vec[0]), "y": float(vec[1]), "z": float(vec[2])}


# ---------------------------------------------------------------------------
# 2. Rig joint mapping & multi-member guard
# ---------------------------------------------------------------------------

def _require_single_member(member_count: Any, *, context: str = "anatomy module") -> int:
    if isinstance(member_count, bool) or not isinstance(member_count, int) or member_count < 1:
        raise MeshLabAdapterError(f"{context}: member_count must be a positive integer")
    if member_count > 1:
        raise MeshLabAdapterError(
            f"{context}: multi-member anatomy variant (member_count={member_count}) is "
            "unsupported until the 36-bone rig contract supports extra chains; "
            "set member_count=1 for single-member packaging"
        )
    return member_count


def adapt_mesh_lab_bones(
    bone_names: list[str] | tuple[str, ...],
    *,
    member_count: int = 1,
) -> tuple[list[str], dict[str, str]]:
    """Map mesh-lab anatomy bone names to canonical Core contract bone names.

    Returns ``(canonical_bones, mapping)``. Rejects multi-member rigs
    (``member_count > 1`` or indexed chains ``Gen02_*``..``Gen04_*``).
    """
    _require_single_member(member_count, context="rig adaptation")
    canonical: list[str] = []
    mapping: dict[str, str] = {}
    for raw in bone_names:
        if not isinstance(raw, str) or not raw.strip():
            raise MeshLabAdapterError(f"invalid bone name: {raw!r}")
        match = _INDEXED_GEN_BONE_RE.match(raw)
        if match:
            member_idx = int(match.group(1))
            if member_idx > 1:
                raise MeshLabAdapterError(
                    f"multi-member bone {raw!r} is unsupported until the 36-bone rig "
                    "contract supports extra chains"
                )
        if raw in MESH_LAB_SINGLE_MEMBER_BONE_MAP:
            target = MESH_LAB_SINGLE_MEMBER_BONE_MAP[raw]
        elif raw in CANONICAL_GENITAL_BONES:
            target = raw
        else:
            raise MeshLabAdapterError(f"unmapped mesh-lab anatomy bone: {raw!r}")
        mapping[raw] = target
        if target not in canonical:
            canonical.append(target)
    return canonical, mapping


# ---------------------------------------------------------------------------
# 3. Anatomy manifest & procedural skinned GLB packaging
# ---------------------------------------------------------------------------

def load_mesh_lab_anatomy_profiles(path: str | Path) -> dict[str, dict[str, Any]]:
    """Load ``anthroforge-v2/species-mesh-lab/anatomy_profiles.v1.json``."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema") != "anthroforge.adult-anatomy-profiles" or data.get("version") != 1:
        raise MeshLabAdapterError("unsupported mesh-lab anatomy_profiles schema")
    profiles = data.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        raise MeshLabAdapterError("mesh-lab anatomy_profiles has no profiles")
    return profiles


def _default_part_id(profile_id: str) -> str:
    if profile_id in DEFAULT_PART_IDS:
        return DEFAULT_PART_IDS[profile_id]
    slug = re.sub(r"[^a-z0-9]+", "_", profile_id.lower()).strip("_")
    return f"anatomy.genital.{slug}.v1"


def build_part_manifest_from_profile(
    profile: dict[str, Any],
    *,
    part_id: str | None = None,
    member_count: int | None = None,
    mesh_filename: str = "mesh.glb",
    adult_content_enabled: bool = False,
) -> dict[str, Any]:
    """Convert a single-member mesh-lab anatomy profile into an ``anthroforge.part`` manifest.

    Adult-only anatomy stays disabled by default: callers must pass
    ``adult_content_enabled=True`` explicitly.
    """
    if not isinstance(profile, dict):
        raise MeshLabAdapterError("anatomy profile must be an object")
    profile_id = profile.get("id")
    if not isinstance(profile_id, str) or not profile_id.strip():
        raise MeshLabAdapterError("anatomy profile requires a non-empty 'id'")
    if profile.get("adult_only") is not True:
        raise MeshLabAdapterError(f"{profile_id}: adult_only=true is required")
    if not adult_content_enabled:
        raise MeshLabAdapterError(
            f"{profile_id}: adult-only anatomy is disabled by default; "
            "pass adult_content_enabled=True to explicitly enable adult anatomy"
        )

    count = profile.get("default_member_count", 1) if member_count is None else member_count
    _require_single_member(count, context=profile_id)

    plans = list(profile.get("compatible_plans") or [])
    if not plans or not set(plans) <= BODY_PLANS:
        raise MeshLabAdapterError(f"{profile_id}: compatible_plans must be a non-empty subset of {sorted(BODY_PLANS)}")

    source_bones = ["Pelvis", "GenBase", "GenSac", "Gen01_01", "Gen01_02", "Gen01_03", "Gen01_04", "Gen01_05"]
    canonical_bones, bone_mapping = adapt_mesh_lab_bones(source_bones, member_count=count)

    resolved_id = part_id or _default_part_id(profile_id)
    manifest: dict[str, Any] = {
        "format": PART_FORMAT,
        "version": PART_VERSION,
        "id": resolved_id,
        "label": str(profile.get("label") or profile_id),
        "kind": "anatomy",
        "adult_only": True,
        "sockets": [GENITAL_SOCKET],
        "meshes": {"lod0": mesh_filename},
        "skin": {
            "mode": "own-weights",
            "bones": canonical_bones,
        },
        "plan_fit": {
            "plans": plans,
            "socket_by_plan": {plan: GENITAL_SOCKET for plan in plans},
            "excluded_plans": [],
        },
        "function": {
            "genital": {
                "morph_channels": sorted(GENITAL_MORPH_CHANNELS),
                "motion": {
                    "chain": list(GENITAL_CHAIN),
                    "collision_profile": "pelvis.genital.clearance.v1",
                },
            }
        },
        "provenance": {
            "source_system": "species-mesh-lab",
            "source_profile_id": profile_id,
            "source_axes": MESH_LAB_AXES,
            "canonical_axes": CANONICAL_AXES,
            "bone_mapping": bone_mapping,
        },
    }
    errors = validate_part_manifest(manifest, require_mesh_files=False)
    if errors:
        raise MeshLabAdapterError("; ".join(errors))
    return manifest


def adapt_anatomy_instance(
    instance_data: dict[str, Any],
    profiles: dict[str, dict[str, Any]],
    *,
    body_plan: str = "plan.biped",
    adult_content_enabled: bool = False,
    part_id: str | None = None,
    mesh_filename: str = "mesh.glb",
) -> dict[str, Any]:
    """Adapt an ``anthroforge.anatomy-instance`` record to Core ``anthroforge.part`` metadata."""
    if not isinstance(instance_data, dict):
        raise MeshLabAdapterError("anatomy instance must be a JSON object")
    if (
        instance_data.get("format") != ANATOMY_INSTANCE_FORMAT
        or instance_data.get("version") != ANATOMY_INSTANCE_VERSION
    ):
        raise MeshLabAdapterError(
            f"expected format {ANATOMY_INSTANCE_FORMAT!r} v{ANATOMY_INSTANCE_VERSION}"
        )
    profile_id = instance_data.get("profile_id")
    if profile_id not in profiles:
        raise MeshLabAdapterError(f"unknown anatomy profile: {profile_id!r}")
    profile = profiles[profile_id]
    if not instance_data.get("adult_only", False) or not profile.get("adult_only", False):
        raise MeshLabAdapterError("adult-only anatomy instances must declare adult_only=true")
    if not adult_content_enabled:
        raise MeshLabAdapterError(
            f"{profile_id}: adult-only anatomy is disabled by default; "
            "pass adult_content_enabled=True to explicitly enable adult anatomy"
        )
    if body_plan not in profile.get("compatible_plans", []):
        raise MeshLabAdapterError(f"{profile_id} is incompatible with body plan {body_plan!r}")

    count = instance_data.get("member_count")
    if count is None:
        count = profile.get("default_member_count", 1)
    _require_single_member(count, context=f"instance {instance_data.get('instance_id', profile_id)}")

    manifest = build_part_manifest_from_profile(
        profile,
        part_id=part_id,
        member_count=count,
        mesh_filename=mesh_filename,
        adult_content_enabled=True,
    )
    socket_offset = _convert_offset_dict(instance_data.get("socket_offset") or {})
    manifest["provenance"]["source_format"] = ANATOMY_INSTANCE_FORMAT
    manifest["provenance"]["instance_id"] = instance_data.get("instance_id")
    manifest["provenance"]["canonical_socket_offset_m"] = socket_offset
    return manifest


# ---------------------------------------------------------------------------
# Procedural single-member skinned GLB generator (no Blender required)
# ---------------------------------------------------------------------------

def _make_uv_ellipsoid(
    center: tuple[float, float, float],
    radii: tuple[float, float, float],
    *,
    segments: int = 16,
    rings: int = 10,
) -> tuple[np.ndarray, np.ndarray]:
    """Generate a closed, outward-wound UV ellipsoid in mesh-lab Z-up space."""
    cx, cy, cz = center
    rx, ry, rz = radii
    verts: list[tuple[float, float, float]] = [(cx, cy, cz + rz)]
    for r in range(1, rings):
        phi = math.pi * r / rings
        sp, cp = math.sin(phi), math.cos(phi)
        for s in range(segments):
            theta = 2.0 * math.pi * s / segments
            verts.append((
                cx + rx * sp * math.cos(theta),
                cy + ry * sp * math.sin(theta),
                cz + rz * cp,
            ))
    verts.append((cx, cy, cz - rz))

    tris: list[tuple[int, int, int]] = []
    # Top cap
    for s in range(segments):
        s_next = (s + 1) % segments
        tris.append((0, 1 + s, 1 + s_next))
    # Middle quads
    for r in range(rings - 2):
        row0 = 1 + r * segments
        row1 = 1 + (r + 1) * segments
        for s in range(segments):
            s_next = (s + 1) % segments
            a, b = row0 + s, row0 + s_next
            c, d = row1 + s_next, row1 + s
            tris.append((a, d, c))
            tris.append((a, c, b))
    # Bottom cap
    south = len(verts) - 1
    last_row = 1 + (rings - 2) * segments
    for s in range(segments):
        s_next = (s + 1) % segments
        tris.append((south, last_row + s_next, last_row + s))

    return np.asarray(verts, dtype=np.float64), np.asarray(tris, dtype=np.uint32)


def _make_tapered_tube(
    z_values: list[float],
    radii: list[float],
    *,
    sides: int = 16,
) -> tuple[np.ndarray, np.ndarray]:
    """Generate a closed, outward-wound tapered tube along +Z in mesh-lab Z-up space."""
    verts: list[tuple[float, float, float]] = []
    for z, rad in zip(z_values, radii):
        for i in range(sides):
            a = 2.0 * math.pi * i / sides
            verts.append((rad * math.cos(a), rad * math.sin(a), z))
    bottom_center = len(verts)
    verts.append((0.0, 0.0, z_values[0]))
    top_center = len(verts)
    verts.append((0.0, 0.0, z_values[-1]))

    tris: list[tuple[int, int, int]] = []
    for j in range(len(z_values) - 1):
        row0 = j * sides
        row1 = (j + 1) * sides
        for i in range(sides):
            i_next = (i + 1) % sides
            a, b = row0 + i, row0 + i_next
            c, d = row1 + i_next, row1 + i
            tris.append((a, b, c))
            tris.append((a, c, d))
    # Bottom cap (-Z normal)
    for i in range(sides):
        i_next = (i + 1) % sides
        tris.append((bottom_center, i_next, i))
    # Top cap (+Z normal)
    top_row = (len(z_values) - 1) * sides
    for i in range(sides):
        i_next = (i + 1) % sides
        tris.append((top_center, top_row + i, top_row + i_next))

    return np.asarray(verts, dtype=np.float64), np.asarray(tris, dtype=np.uint32)


def _compute_vertex_normals(pos: np.ndarray, tris: np.ndarray) -> np.ndarray:
    v0 = pos[tris[:, 0]]
    v1 = pos[tris[:, 1]]
    v2 = pos[tris[:, 2]]
    fn = np.cross(v1 - v0, v2 - v0)
    vn = np.zeros_like(pos, dtype=np.float64)
    for c in range(3):
        np.add.at(vn[:, c], tris[:, 0], fn[:, c])
        np.add.at(vn[:, c], tris[:, 1], fn[:, c])
        np.add.at(vn[:, c], tris[:, 2], fn[:, c])
    norms = np.linalg.norm(vn, axis=1, keepdims=True)
    norms = np.where(norms > 1e-12, norms, 1.0)
    return (vn / norms).astype(np.float32)


def build_anatomy_part_glb(
    profile: dict[str, Any],
    out_path: str | Path,
    *,
    scale: float = 1.0,
) -> Path:
    """Build a valid, skinned glTF 2.0 ``.glb`` for a single-member anatomy profile.

    Constructs the procedural base, sac, and single member in mesh-lab Z-up space,
    converts all positions and joint origins once at the boundary via
    :func:`mesh_lab_to_canonical_xyz`, and binds vertices to the canonical
    ``Pelvis / GenBase / GenScrot / Gen01..Gen04`` skeleton.
    """
    if not (0.15 <= scale <= 8.0):
        raise MeshLabAdapterError("scale must be between 0.15 and 8.0")
    dims = profile["dimensions_m"]
    length = float(dims["length"]) * scale
    girth = float(dims["girth"]) * scale
    sac_w = float(dims["sac_width"]) * scale
    sac_h = float(dims["sac_height"]) * scale
    start_z = 0.04 * scale

    # 1. Author in mesh-lab Z-up space
    base_v, base_t = _make_uv_ellipsoid((0.0, 0.0, 0.0), (girth * 0.78, girth * 0.70, 0.05 * scale))
    sac_v, sac_t = _make_uv_ellipsoid((0.0, -0.015 * scale, -sac_h * 0.36), (sac_w * 0.45, sac_w * 0.40, sac_h * 0.55))

    stations = profile["shape"]["stations"]
    z_vals = [start_z + length * float(s["t"]) for s in stations]
    r_vals = [max(1e-4, girth * float(s["radius"])) for s in stations]
    mem_v, mem_t = _make_tapered_tube(z_vals, r_vals)

    # Canonical joint indices: 0=Pelvis, 1=GenBase, 2=GenScrot, 3=Gen01, 4=Gen02, 5=Gen03, 6=Gen04
    base_j = np.zeros((len(base_v), 4), dtype=np.uint16)
    base_j[:, 0] = 1
    base_w = np.zeros((len(base_v), 4), dtype=np.float32)
    base_w[:, 0] = 1.0

    sac_j = np.zeros((len(sac_v), 4), dtype=np.uint16)
    sac_j[:, 0] = 2
    sac_w_arr = np.zeros((len(sac_v), 4), dtype=np.float32)
    sac_w_arr[:, 0] = 1.0

    mem_j = np.zeros((len(mem_v), 4), dtype=np.uint16)
    mem_w = np.zeros((len(mem_v), 4), dtype=np.float32)
    for idx, z in enumerate(mem_v[:, 2]):
        t = max(0.0, min(0.999999, (z - start_z) / max(length, 1e-6)))
        seg = min(3, int(t * 4))
        mem_j[idx, 0] = 3 + seg  # Gen01..Gen04
        mem_w[idx, 0] = 1.0

    # Combine meshes
    v_zup = np.vstack([base_v, sac_v, mem_v])
    off_sac = len(base_v)
    off_mem = off_sac + len(sac_v)
    tris = np.vstack([base_t, sac_t + off_sac, mem_t + off_mem]).astype(np.uint32)
    joints_0 = np.vstack([base_j, sac_j, mem_j])
    weights_0 = np.vstack([base_w, sac_w_arr, mem_w])

    # Joint world positions in mesh-lab Z-up space
    joint_heads_zup = np.array([
        [0.0, 0.0, 0.0],                        # Pelvis
        [0.0, 0.0, 0.0],                        # GenBase
        [0.0, -0.015 * scale, -sac_h * 0.25],   # GenScrot
        [0.0, 0.0, start_z + 0.00 * length],    # Gen01
        [0.0, 0.0, start_z + 0.25 * length],    # Gen02
        [0.0, 0.0, start_z + 0.50 * length],    # Gen03
        [0.0, 0.0, start_z + 0.75 * length],    # Gen04
    ], dtype=np.float64)

    # 2. Single-boundary coordinate conversion -> canonical Y-up, Z-forward
    pos_canon = mesh_lab_to_canonical_xyz(v_zup).astype(np.float32)
    nrm_canon = _compute_vertex_normals(pos_canon.astype(np.float64), tris)
    joint_heads = mesh_lab_to_canonical_xyz(joint_heads_zup)

    # Inverse bind matrices (column-major 4x4 translation(-world_pos))
    ibms = np.zeros((len(CANONICAL_GENITAL_BONES), 16), dtype=np.float32)
    for i, head in enumerate(joint_heads):
        m = np.eye(4, dtype=np.float32)
        m[0, 3] = float(-head[0])
        m[1, 3] = float(-head[1])
        m[2, 3] = float(-head[2])
        ibms[i] = m.T.ravel()  # glTF MAT4 is column-major

    # Relative node translations
    parents = [-1, 0, 1, 1, 3, 4, 5]
    rel_translations = []
    for i, parent in enumerate(parents):
        delta = joint_heads[i] if parent < 0 else (joint_heads[i] - joint_heads[parent])
        rel_translations.append([float(delta[0]), float(delta[1]), float(delta[2])])

    # 3. Pack GLB binary buffers
    def pad4(b: bytes) -> bytes:
        return b + b"\x00" * (-len(b) % 4)

    bin_parts: list[bytes] = []
    views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    offset = 0

    def add_accessor(
        arr: np.ndarray,
        comp_type: int,
        acc_type: str,
        *,
        target: int | None = None,
        include_minmax: bool = False,
    ) -> int:
        nonlocal offset
        arr_c = np.ascontiguousarray(arr)
        raw = arr_c.tobytes()
        padded = pad4(raw)
        bv_idx = len(views)
        bv: dict[str, Any] = {
            "buffer": 0,
            "byteOffset": offset,
            "byteLength": len(raw),
        }
        if target is not None:
            bv["target"] = target
        views.append(bv)
        bin_parts.append(padded)
        offset += len(padded)

        acc: dict[str, Any] = {
            "bufferView": bv_idx,
            "componentType": comp_type,
            "count": int(arr_c.shape[0]),
            "type": acc_type,
        }
        if include_minmax:
            acc["min"] = arr_c.min(axis=0).tolist()
            acc["max"] = arr_c.max(axis=0).tolist()
        acc_idx = len(accessors)
        accessors.append(acc)
        return acc_idx

    acc_pos = add_accessor(pos_canon, 5126, "VEC3", target=34962, include_minmax=True)
    acc_nrm = add_accessor(nrm_canon, 5126, "VEC3", target=34962)
    acc_jnt = add_accessor(joints_0, 5123, "VEC4", target=34962)
    acc_wgt = add_accessor(weights_0, 5126, "VEC4", target=34962)
    acc_idx = add_accessor(tris.ravel(), 5125, "SCALAR", target=34963)
    acc_ibm = add_accessor(ibms, 5126, "MAT4")

    # Nodes: 0..6 are joint nodes (Pelvis..Gen04), 7 is skinned mesh node
    nodes: list[dict[str, Any]] = []
    children_map: dict[int, list[int]] = {i: [] for i in range(len(CANONICAL_GENITAL_BONES))}
    for i, parent in enumerate(parents):
        if parent >= 0:
            children_map[parent].append(i)
    for i, name in enumerate(CANONICAL_GENITAL_BONES):
        node: dict[str, Any] = {"name": name, "translation": rel_translations[i]}
        if children_map[i]:
            node["children"] = children_map[i]
        nodes.append(node)
    mesh_node_idx = len(nodes)
    nodes.append({"name": profile["id"], "mesh": 0, "skin": 0})

    bin_blob = b"".join(bin_parts)
    gltf = {
        "asset": {"version": "2.0", "generator": "AnthroForge core.mesh_lab_adapter"},
        "scene": 0,
        "scenes": [{"nodes": [0, mesh_node_idx]}],
        "nodes": nodes,
        "skins": [{
            "name": f"{profile['id']}_skin",
            "inverseBindMatrices": acc_ibm,
            "skeleton": 0,
            "joints": list(range(len(CANONICAL_GENITAL_BONES))),
        }],
        "meshes": [{
            "name": profile["id"],
            "primitives": [{
                "attributes": {
                    "POSITION": acc_pos,
                    "NORMAL": acc_nrm,
                    "JOINTS_0": acc_jnt,
                    "WEIGHTS_0": acc_wgt,
                },
                "indices": acc_idx,
                "mode": 4,
                "material": 0,
            }],
        }],
        "materials": [{
            "name": "anatomy_default",
            "pbrMetallicRoughness": {
                "baseColorFactor": [0.55, 0.42, 0.44, 1.0],
                "metallicFactor": 0.0,
                "roughnessFactor": 0.75,
            },
            "doubleSided": False,
        }],
        "buffers": [{"byteLength": len(bin_blob)}],
        "bufferViews": views,
        "accessors": accessors,
    }
    raw_json = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    json_blob = raw_json + b" " * (-len(raw_json) % 4)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("wb") as fh:
        fh.write(struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(json_blob) + 8 + len(bin_blob)))
        fh.write(struct.pack("<I4s", len(json_blob), b"JSON"))
        fh.write(json_blob)
        fh.write(struct.pack("<I4s", len(bin_blob), b"BIN\x00"))
        fh.write(bin_blob)
    return out_path


def package_anatomy_profile(
    profile: dict[str, Any],
    library_parts_dir: str | Path,
    *,
    part_id: str | None = None,
    member_count: int | None = None,
    scale: float = 1.0,
    adult_content_enabled: bool = False,
) -> tuple[Path, dict[str, Any]]:
    """Package a single-member mesh-lab anatomy profile into ``library/parts/<part_id>/``.

    Writes ``mesh.glb`` and ``part.json``, validates the packaged manifest
    against :func:`core.anatomy.validate_part_manifest` with
    ``require_mesh_files=True``, and returns ``(part_dir, manifest)``.
    """
    manifest = build_part_manifest_from_profile(
        profile,
        part_id=part_id,
        member_count=member_count,
        mesh_filename="mesh.glb",
        adult_content_enabled=adult_content_enabled,
    )
    resolved_id = manifest["id"]
    part_dir = Path(library_parts_dir) / resolved_id
    part_dir.mkdir(parents=True, exist_ok=True)
    mesh_path = part_dir / "mesh.glb"
    build_anatomy_part_glb(profile, mesh_path, scale=scale)
    manifest_path = part_dir / "part.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    errors = validate_part_manifest(manifest, source=str(manifest_path), require_mesh_files=True)
    if errors:
        raise MeshLabAdapterError("; ".join(errors))
    return part_dir, manifest


# ---------------------------------------------------------------------------
# 4. Species coat / surface profile adapter
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ResolvedSurface:
    """Result of adapting a mesh-lab species coat label for Core."""

    source_coat: str
    surface_type: str  # "fur" | "scales" | "feathers"
    fur_profile_id: str | None
    markings: str | None = None

    @property
    def is_fur(self) -> bool:
        return self.surface_type == "fur" and self.fur_profile_id is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_coat": self.source_coat,
            "surface_type": self.surface_type,
            "fur_profile_id": self.fur_profile_id,
            "is_fur": self.is_fur,
            "markings": self.markings,
        }


def adapt_species_surface(
    profile_or_coat: dict[str, Any] | str,
    *,
    fur_library: FurLibrary | None = None,
) -> ResolvedSurface:
    """Resolve a mesh-lab species profile or coat label to a Core ``FurLibrary`` ID
    or an explicit non-fur surface type (``scales`` / ``feathers``)."""
    species_id: str | None = None
    markings: str | None = None
    if isinstance(profile_or_coat, str):
        coat = profile_or_coat.strip()
    elif isinstance(profile_or_coat, dict):
        species_id = profile_or_coat.get("id")
        surface = profile_or_coat.get("surface")
        if not isinstance(surface, dict):
            raise MeshLabAdapterError(f"{species_id or '<profile>'}: missing 'surface' object")
        coat = str(surface.get("coat") or "").strip()
        raw_markings = surface.get("markings")
        markings = str(raw_markings) if raw_markings is not None else None
    else:
        raise MeshLabAdapterError("expected a species profile dict or coat label string")

    if not coat:
        raise MeshLabAdapterError(f"{species_id or '<profile>'}: surface.coat must be non-empty")

    if species_id and species_id in SPECIES_FUR_OVERRIDES:
        surface_type, fur_id = SPECIES_FUR_OVERRIDES[species_id]
    elif coat in COAT_SURFACE_MAP:
        surface_type, fur_id = COAT_SURFACE_MAP[coat]
    else:
        raise MeshLabAdapterError(
            f"unknown mesh-lab coat label {coat!r} "
            f"(supported: {sorted(COAT_SURFACE_MAP)})"
        )

    if fur_id is not None and fur_library is not None:
        fur_library.profile(fur_id)  # verifies ID exists in Core FurLibrary

    return ResolvedSurface(
        source_coat=coat,
        surface_type=surface_type,
        fur_profile_id=fur_id,
        markings=markings,
    )


def adapt_species_profile(
    profile: dict[str, Any],
    *,
    fur_library: FurLibrary | None = None,
) -> dict[str, Any]:
    """Adapt one entry from ``species_profiles.v1.json`` to canonical Core conventions."""
    if not isinstance(profile, dict) or not profile.get("id"):
        raise MeshLabAdapterError("species profile must be an object with an 'id'")
    resolved = adapt_species_surface(profile, fur_library=fur_library)
    adapted = dict(profile)
    adapted["axes"] = dict(CANONICAL_AXES)
    adapted["surface"] = resolved.to_dict()
    adapted["fur"] = (
        {"profile": resolved.fur_profile_id}
        if resolved.is_fur
        else {"profile": None, "surface_type": resolved.surface_type}
    )
    return adapted


def load_and_adapt_species_profiles(
    path: str | Path,
    *,
    fur_library: FurLibrary | None = None,
) -> list[dict[str, Any]]:
    """Load ``species_profiles.v1.json`` and adapt every profile for Core."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if doc.get("schema") != "anthroforge.species-mesh-profiles" or doc.get("version") != 1:
        raise MeshLabAdapterError("unsupported species_profiles schema")
    profiles = doc.get("profiles")
    if not isinstance(profiles, list) or not profiles:
        raise MeshLabAdapterError("species_profiles.v1.json contains no profiles")
    return [adapt_species_profile(p, fur_library=fur_library) for p in profiles]
