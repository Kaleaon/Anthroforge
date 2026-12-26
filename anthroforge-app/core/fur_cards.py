"""Core procedural fur-card and short-zone shell generator.

Runtime dependencies: Python standard library + NumPy only (no Pillow/SciPy),
matching Core geometry and CI constraints.

Consumes:
- :class:`~core.fur.FurLibrary` species coat profiles (``profile_for``) and
  platform budgets (``platform_budget``).
- ``library/materials/fur_card.json`` (alpha-MASK 0.45, double-sided,
  ``KHR_materials_sheen``, ``KHR_materials_anisotropy``, ``rim_fuzz`` off).

Emits skinned glTF-ready primitive dicts with:
- Card UVs in ``[0.02, 0.98]`` with the V axis aligned to the strand direction.
- Explicit unit orthonormal ``TANGENT`` (VEC4) attributes.
- Underlying surface normals copied as root normals (with front-face winding
  oriented to ``+root_normal`` so zero normals read inverted).
- ``JOINTS_0`` and ``WEIGHTS_0`` copied from the nearest body/head vertices.
"""

from __future__ import annotations

import hashlib
import math
import struct
import threading
import zlib
from dataclasses import dataclass
from typing import Any

import numpy as np

from .bases import BasePackage
from .errors import FurDataError
from .fur import FurLibrary, REGIONS
from .geometry import build_gltf_material_spec
from .materials import MaterialRegistry, is_hex_color, srgb_hex_to_rgb01

_PNG_CACHE_LOCK = threading.RLock()
_FUR_CARD_PNG_CACHE: dict[tuple[str, str, str], bytes] = {}


@dataclass(frozen=True)
class FurBudget:
    """Resolved triangle, draw-call, and shell caps from FurLibrary.platform_budget()."""

    platform: str
    tier: str
    fur_tris_max: int
    draw_calls_max: int
    shell_layers_max: int
    shells_enabled: bool
    tris_per_card: int
    card_segments: int


@dataclass
class FurCardBuildResult:
    """Generated fur-card (and optional shell) primitives + material spec + budget summary."""

    primitives: list[dict[str, Any]]
    material_spec: dict[str, Any]
    budget: FurBudget
    card_count: int
    card_triangles: int
    shell_layers: int
    shell_triangles: int
    total_triangles: int
    draw_calls: int
    profile_id: str
    regions_sampled: list[str]

    def summary_dict(self) -> dict[str, Any]:
        return {
            "profile": self.profile_id,
            "platform": self.budget.platform,
            "tier": self.budget.tier,
            "card_count": self.card_count,
            "card_triangles": self.card_triangles,
            "shell_layers": self.shell_layers,
            "shell_triangles": self.shell_triangles,
            "total_triangles": self.total_triangles,
            "draw_calls": self.draw_calls,
            "fur_tris_max": self.budget.fur_tris_max,
            "draw_calls_max": self.budget.draw_calls_max,
            "shell_layers_max": self.budget.shell_layers_max,
            "regions_sampled": list(self.regions_sampled),
        }


def resolve_fur_budget(
    fur_lib: FurLibrary,
    platform: str = "desktop_glb",
    *,
    tier: str | None = None,
) -> FurBudget:
    """Resolve triangle, draw-call, and shell caps via ``FurLibrary.platform_budget()``."""
    raw = fur_lib.platform_budget(platform)
    zones_doc = fur_lib.budgets.get("zones_lod0", {})
    default_tpc = int(zones_doc.get("tris_per_card", 8))

    if platform == "desktop_glb":
        resolved_tier = tier or "LOD0"
        tris_max = int(raw.get("fur_lod0_tris_max", 48000))
        if resolved_tier == "LOD1":
            tris_max = tris_max // 2
        elif resolved_tier == "LOD2":
            tris_max = tris_max // 4
        draw_calls_max = int(raw.get("fur_draw_calls_max", 3))
        shell_layers_max = int(raw.get("shell_layers_max", 8))
        shells_enabled = resolved_tier in ("LOD0", "LOD1") and shell_layers_max > 0 and draw_calls_max >= 2
        if resolved_tier == "LOD1":
            shell_layers_max = min(shell_layers_max, 3)
        segs = max(1, default_tpc // 2)
        return FurBudget(
            platform=platform,
            tier=resolved_tier,
            fur_tris_max=tris_max,
            draw_calls_max=draw_calls_max,
            shell_layers_max=shell_layers_max if shells_enabled else 0,
            shells_enabled=shells_enabled,
            tris_per_card=2 * segs,
            card_segments=segs,
        )

    if platform == "webgl_mobile":
        tiers = raw.get("tiers", {})
        resolved_tier = (tier or "high").lower()
        if resolved_tier not in tiers:
            raise FurDataError(
                f"unknown webgl_mobile tier {resolved_tier!r} (holds {sorted(tiers)})"
            )
        t_cfg = tiers[resolved_tier]
        tris_max = int(t_cfg.get("fur_lod0_tris_max") or t_cfg.get("fur_lod1_tris_max") or 12000)
        draw_calls_max = int(t_cfg.get("fur_draw_calls_max", 1))
        shells_enabled = False
        segs = 2 if resolved_tier == "low" else max(2, default_tpc // 2)
        return FurBudget(
            platform=platform,
            tier=resolved_tier,
            fur_tris_max=tris_max,
            draw_calls_max=draw_calls_max,
            shell_layers_max=0,
            shells_enabled=shells_enabled,
            tris_per_card=2 * segs,
            card_segments=segs,
        )

    if platform == "second_life":
        sl_tris = raw.get("fur_attachment_tris", {})
        resolved_tier = tier or "High"
        if resolved_tier not in sl_tris:
            raise FurDataError(
                f"unknown second_life LOD {resolved_tier!r} (holds {sorted(sl_tris)})"
            )
        per_face_cap = int(raw.get("tris_per_face_max", 21800))
        tris_max = min(int(sl_tris[resolved_tier]), per_face_cap)
        draw_calls_max = min(int(raw.get("material_faces_max", 8)), 1)
        segs = 1 if resolved_tier == "Lowest" else (2 if resolved_tier in ("Low", "Medium") else 4)
        return FurBudget(
            platform=platform,
            tier=resolved_tier,
            fur_tris_max=tris_max,
            draw_calls_max=draw_calls_max,
            shell_layers_max=0,
            shells_enabled=False,
            tris_per_card=2 * segs,
            card_segments=segs,
        )

    raise FurDataError(f"unsupported fur budget platform: {platform!r}")


def _encode_rgba_png(rgba: np.ndarray) -> bytes:
    """Encode an ``(H, W, 4)`` uint8 array as a valid RGBA PNG using stdlib zlib/struct."""
    h, w, c = rgba.shape
    assert c == 4 and rgba.dtype == np.uint8

    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    # Prepend filter byte 0 to each scanline
    raw_rows = np.concatenate(
        [np.zeros((h, 1), dtype=np.uint8), rgba.reshape(h, w * 4)], axis=1
    ).tobytes()
    idat = zlib.compress(raw_rows, level=6)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", idat)
        + _chunk(b"IEND", b"")
    )


def build_fur_card_texture_png(
    root_hex: str,
    tip_hex: str,
    pattern: str = "agouti",
    *,
    size: int = 128,
) -> bytes:
    """Generate a deterministic procedural RGBA fur-card texture (root->tip gradient + alpha mask)."""
    key = (root_hex.lower(), tip_hex.lower(), pattern.lower())
    with _PNG_CACHE_LOCK:
        cached = _FUR_CARD_PNG_CACHE.get(key)
        if cached is not None:
            return cached

    rr, rg, rb = srgb_hex_to_rgb01(root_hex if is_hex_color(root_hex) else "#4c3520")
    tr, tg, tb = srgb_hex_to_rgb01(tip_hex if is_hex_color(tip_hex) else "#c39a68")

    # v=0 at bottom of image (root), v=1 at top (tip) -> glTF UV v=0 at top, v=1 at bottom;
    # keep symmetric vertical gradient so both conventions read cleanly with root at v=0.
    u = np.linspace(0.0, 1.0, size, dtype=np.float64)[None, :]
    v = np.linspace(0.0, 1.0, size, dtype=np.float64)[:, None]

    # 5 overlapping tapered fur tufts along V so alpha MASK (cutoff 0.45) cuts crisp strands
    strand_specs = (
        (0.18, 0.14, 0.84),
        (0.34, 0.16, 0.94),
        (0.50, 0.18, 0.98),
        (0.66, 0.16, 0.92),
        (0.82, 0.14, 0.82),
    )
    alpha = np.zeros((size, size), dtype=np.float64)
    strand_var = np.zeros((size, size), dtype=np.float64)
    for idx, (cx, half_w, tip_v) in enumerate(strand_specs):
        # Taper strand width from root (v=0) to tip (v=tip_v)
        v_norm = np.clip(v / tip_v, 0.0, 1.0)
        w_at_v = half_w * np.power(np.maximum(1.0 - v_norm, 0.0), 0.72) + 0.008
        dist = np.abs(u - cx) / np.maximum(w_at_v, 1e-4)
        mask = np.clip(1.0 - dist * dist, 0.0, 1.0) * (v <= tip_v)
        # Keep root base slightly rounded/solid
        root_fade = np.clip(v / 0.06, 0.25, 1.0)
        s_a = mask * root_fade
        better = s_a > alpha
        alpha = np.where(better, s_a, alpha)
        strand_var = np.where(better, 0.92 + 0.16 * ((idx % 3) / 2.0), strand_var)

    # Root-to-tip colour gradient
    t_grad = np.clip(v, 0.0, 1.0)
    if pattern in ("agouti", "banded"):
        # Darker mid-shaft agouti band around v=0.55
        band = np.exp(-((t_grad - 0.55) / 0.16) ** 2)
        t_eff = np.clip(t_grad * (1.0 - 0.35 * band), 0.0, 1.0)
    elif pattern == "tipped":
        t_eff = np.power(t_grad, 2.0)
    else:
        t_eff = 0.35 + 0.65 * t_grad

    r_ch = np.clip((rr * (1.0 - t_eff) + tr * t_eff) * strand_var, 0.0, 1.0)
    g_ch = np.clip((rg * (1.0 - t_eff) + tg * t_eff) * strand_var, 0.0, 1.0)
    b_ch = np.clip((rb * (1.0 - t_eff) + tb * t_eff) * strand_var, 0.0, 1.0)
    a_ch = np.clip(alpha * 1.15, 0.0, 1.0)

    rgba = np.empty((size, size, 4), dtype=np.uint8)
    rgba[..., 0] = np.round(r_ch * 255.0).astype(np.uint8)
    rgba[..., 1] = np.round(g_ch * 255.0).astype(np.uint8)
    rgba[..., 2] = np.round(b_ch * 255.0).astype(np.uint8)
    rgba[..., 3] = np.round(a_ch * 255.0).astype(np.uint8)

    png_bytes = _encode_rgba_png(rgba)
    with _PNG_CACHE_LOCK:
        if len(_FUR_CARD_PNG_CACHE) >= 64:
            _FUR_CARD_PNG_CACHE.clear()
        _FUR_CARD_PNG_CACHE[key] = png_bytes
    return png_bytes


def _effective_region_params(
    profile: dict[str, Any],
    character_fur: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Merge species profile regions with character fur overrides and optional season scaling."""
    regions_out: dict[str, dict[str, Any]] = {}
    season = character_fur.get("season")
    season_cfg = (profile.get("seasonal") or {}).get(str(season)) if season else None
    dens_scale = float(season_cfg.get("density_scale", 1.0)) if isinstance(season_cfg, dict) else 1.0
    overrides = character_fur.get("overrides") or {}

    for reg, params in (profile.get("regions") or {}).items():
        if reg not in REGIONS or not isinstance(params, dict):
            continue
        merged = {
            "density": float(np.clip(float(params["density"]) * dens_scale, 0.0, 1.0)),
            "length_m": float(params["length_m"]),
            "length_variation": float(params.get("length_variation", 0.25)),
            "curl": float(params.get("curl", 0.0)),
            "clump": float(params.get("clump", 0.35)),
            "frizz": float(params.get("frizz", 0.2)),
            "colour": dict(params.get("colour") or {}),
            "layer": dict(params.get("layer") or {}),
        }
        ov = overrides.get(reg)
        if isinstance(ov, dict):
            for k in ("density", "length_m", "length_variation", "curl", "clump", "frizz"):
                if k in ov:
                    merged[k] = float(ov[k])
            if isinstance(ov.get("colour"), dict):
                merged["colour"].update(ov["colour"])
        regions_out[reg] = merged
    return regions_out


def _classify_body_vertices_to_fur_regions(
    base: BasePackage,
    pos_yup: np.ndarray,
) -> list[str]:
    """Map each body vertex (0..body_end) to a canonical core.fur.REGIONS name."""
    n = min(int(base.body_end), len(pos_yup))
    y = pos_yup[:n, 1]
    z = pos_yup[:n, 2]
    y_min = float(y.min()) if n else 0.0
    y_max = float(y.max()) if n else 1.7
    y_span = max(y_max - y_min, 1e-4)
    y_norm = (y - y_min) / y_span

    # Default mapping from HM08 12 tissue regions to canonical fur regions
    tissue_to_fur = {
        "neck": "ruff",
        "chest": "torso.front",
        "abdomen": "torso.front",
        "flanks": "torso.front",
        "back": "torso.back",
        "glutes": "pelvis",
        "upper_arm": "arms",
        "forearm": "arms",
        "hand": "hands",
        "thigh": "legs",
        "calf": "legs",
        "foot": "feet",
    }

    if base.region_weights is not None and len(base.region_weights) >= n:
        dom_idx = np.argmax(base.region_weights[:n], axis=1)
        t_names = base.tissue_region_names
        out = [tissue_to_fur.get(t_names[int(i)], "torso.front") for i in dom_idx]
    else:
        out = ["torso.front"] * n

    # Refine head/scalp/cheeks/muzzle and upper-back ruff from Y/Z coordinates
    z_mid = float(np.median(z)) if n else 0.0
    for i in range(n):
        yn = float(y_norm[i])
        if yn >= 0.90:
            out[i] = "scalp"
        elif yn >= 0.85:
            out[i] = "muzzle" if z[i] > z_mid + 0.06 else "cheeks"
        elif yn >= 0.78 and out[i] in ("torso.front", "torso.back", "ruff"):
            out[i] = "ruff"
    return out


def _unit_rows_f64(arr: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    safe = np.where(norms > 1e-12, norms, 1.0)
    out = arr / safe
    zero = (norms[:, 0] <= 1e-12)
    if np.any(zero):
        out[zero] = np.array([0.0, 1.0, 0.0], dtype=np.float64)
    return out


def _build_card_ribbons_vectorized(
    roots: np.ndarray,
    normals: np.ndarray,
    lengths: np.ndarray,
    widths: np.ndarray,
    curls: np.ndarray,
    joints: np.ndarray | None,
    weights: np.ndarray | None,
    *,
    segments: int,
) -> dict[str, Any]:
    """Build tapered curved fur-card ribbons in pure vectorized NumPy.

    Every card has:
    - ``TEXCOORD_0`` in ``[0.02, 0.98]`` with V along the strand direction.
    - ``NORMAL`` copied from the underlying surface root normal.
    - Front-face winding aligned with ``+root_normal`` (zero inverted normals).
    - Explicit unit orthonormal ``TANGENT`` (VEC4, ``w = +1.0``).
    - ``JOINTS_0`` and ``WEIGHTS_0`` copied from the anchor vertex.
    """
    n_cards = len(roots)
    n_rows = segments + 1
    verts_per_card = 2 * n_rows
    tris_per_card = 2 * segments

    # Flow direction F along the surface (gravity-biased downward -Y, projected onto tangent plane)
    n_unit = _unit_rows_f64(normals)
    down = np.broadcast_to(np.array([0.0, -1.0, 0.0], dtype=np.float64), n_unit.shape)
    fallback = np.broadcast_to(np.array([0.0, 0.0, -1.0], dtype=np.float64), n_unit.shape)
    flow = down - np.einsum("ij,ij->i", down, n_unit)[:, None] * n_unit
    flow_len = np.linalg.norm(flow, axis=1)
    need_fb = flow_len < 1e-3
    if np.any(need_fb):
        fb = fallback - np.einsum("ij,ij->i", fallback, n_unit)[:, None] * n_unit
        flow = np.where(need_fb[:, None], fb, flow)
    f_unit = _unit_rows_f64(flow)

    # Side tangent S = normalize(F x N) => S x F = +N (front face points along +root_normal)
    s_unit = _unit_rows_f64(np.cross(f_unit, n_unit))

    # Row parameter t in [0, 1] from root to tip
    t_vals = np.linspace(0.0, 1.0, n_rows, dtype=np.float64)  # (n_rows,)
    # Slight outward lift so cards shingle cleanly above skin without intersecting it,
    # plus gentle curl droop near the tip.
    lift = 0.0015 + (0.22 * t_vals - 0.08 * (t_vals ** 2))[None, :] * lengths[:, None]
    along = (t_vals[None, :] * lengths[:, None]) * (1.0 - 0.15 * curls[:, None] * (t_vals[None, :] ** 2))
    half_w = 0.5 * widths[:, None] * (1.0 - 0.65 * (t_vals[None, :] ** 1.3))

    # Centerline points: (n_cards, n_rows, 3)
    center = (
        roots[:, None, :]
        + along[:, :, None] * f_unit[:, None, :]
        + lift[:, :, None] * n_unit[:, None, :]
    )
    offset_s = half_w[:, :, None] * s_unit[:, None, :]
    left_pts = center - offset_s
    right_pts = center + offset_s

    # Interleave left/right per row: (n_cards, n_rows, 2, 3) -> (n_cards * verts_per_card, 3)
    pts = np.stack([left_pts, right_pts], axis=2).reshape(n_cards * verts_per_card, 3)

    # Copy root normals & unit orthonormal tangents (T = S, w = +1.0 -> B = N x T = +F = +V)
    nrm_out = np.repeat(n_unit, verts_per_card, axis=0)
    tan_xyz = np.repeat(s_unit, verts_per_card, axis=0)
    tan_out = np.concatenate(
        [tan_xyz, np.ones((len(tan_xyz), 1), dtype=np.float64)], axis=1
    ).astype(np.float32)

    # UVs: u in [0.02, 0.98], v in [0.02, 0.98] along strand direction
    v_uv = 0.02 + 0.96 * t_vals
    card_uv = np.empty((n_rows, 2, 2), dtype=np.float32)
    card_uv[:, 0, 0] = 0.02
    card_uv[:, 1, 0] = 0.98
    card_uv[:, 0, 1] = v_uv.astype(np.float32)
    card_uv[:, 1, 1] = v_uv.astype(np.float32)
    uvs_out = np.tile(card_uv.reshape(verts_per_card, 2), (n_cards, 1))

    # Triangle indices per card: (left_r, right_r, right_{r+1}) and (left_r, right_{r+1}, left_{r+1})
    base_tris = np.empty((tris_per_card, 3), dtype=np.int64)
    for r in range(segments):
        l0 = 2 * r
        r0 = 2 * r + 1
        l1 = 2 * (r + 1)
        r1 = 2 * (r + 1) + 1
        base_tris[2 * r] = (l0, r0, r1)
        base_tris[2 * r + 1] = (l0, r1, l1)
    offsets = (np.arange(n_cards, dtype=np.int64) * verts_per_card)[:, None, None]
    tris_out = (base_tris[None, :, :] + offsets).reshape(n_cards * tris_per_card, 3)

    out: dict[str, Any] = {
        "positions": pts.astype(np.float64),
        "normals": nrm_out.astype(np.float32),
        "uvs": uvs_out,
        "tangents": tan_out,
        "triangles": tris_out,
    }
    if joints is not None and weights is not None:
        out["joints_0"] = np.repeat(joints, verts_per_card, axis=0).astype(np.uint16)
        out["weights_0"] = np.repeat(weights, verts_per_card, axis=0).astype(np.float32)
    return out


def _build_short_zone_shells(
    pos_yup: np.ndarray,
    nrm_yup: np.ndarray,
    body_triangles: np.ndarray,
    vert_regions: list[str],
    joints_0: np.ndarray | None,
    weights_0: np.ndarray | None,
    *,
    max_tris: int,
    max_layers: int,
    shell_height_m: float,
) -> tuple[dict[str, Any] | None, int, int]:
    """Build compact short-zone fur shell layers offset outward along body surface normals."""
    if max_tris <= 0 or max_layers <= 0 or len(body_triangles) == 0:
        return None, 0, 0

    n_body = len(vert_regions)
    short_zones = frozenset({"torso.front", "pelvis"})
    v_is_short = np.array([r in short_zones for r in vert_regions], dtype=bool)
    in_bounds = (body_triangles < n_body).all(axis=1)
    tri_mask = in_bounds & v_is_short[np.minimum(body_triangles, max(n_body - 1, 0))].all(axis=1)
    short_tris = body_triangles[tri_mask]
    if len(short_tris) == 0:
        return None, 0, 0

    # Cap layers and sub-sample short-zone faces if needed to stay strictly within max_tris
    n_layers = min(int(max_layers), 3)
    max_tris_per_layer = max_tris // n_layers
    if max_tris_per_layer < 32:
        n_layers = 1
        max_tris_per_layer = max_tris
    if len(short_tris) > max_tris_per_layer:
        stride = int(math.ceil(len(short_tris) / max_tris_per_layer))
        short_tris = short_tris[::stride]
    if len(short_tris) == 0:
        return None, 0, 0

    used_verts = np.unique(short_tris.ravel())
    remap = np.empty(len(pos_yup), dtype=np.int64)
    remap[used_verts] = np.arange(len(used_verts), dtype=np.int64)
    local_tris = remap[short_tris]

    base_p = pos_yup[used_verts]
    base_n = _unit_rows_f64(nrm_yup[used_verts])
    n_v = len(used_verts)

    # Tangent frame along surface for anisotropy (V along strand flow)
    down = np.broadcast_to(np.array([0.0, -1.0, 0.0], dtype=np.float64), base_n.shape)
    flow = down - np.einsum("ij,ij->i", down, base_n)[:, None] * base_n
    f_unit = _unit_rows_f64(flow)
    s_unit = _unit_rows_f64(np.cross(f_unit, base_n))
    base_tan = np.concatenate([s_unit, np.ones((n_v, 1), dtype=np.float64)], axis=1).astype(np.float32)

    # Smooth cylindrical UVs in [0.02, 0.98]
    y_lo, y_hi = float(base_p[:, 1].min()), float(base_p[:, 1].max())
    v_coord = 0.02 + 0.96 * (base_p[:, 1] - y_lo) / max(y_hi - y_lo, 1e-4)
    theta = (np.arctan2(base_p[:, 0], base_p[:, 2]) + math.pi) / (2.0 * math.pi)
    u_coord = 0.02 + 0.96 * theta
    base_uv = np.stack([u_coord, v_coord], axis=1).astype(np.float32)

    layer_pos = []
    layer_tris = []
    step_m = max(min(shell_height_m, 0.015) / max(n_layers, 1), 0.0025)
    for li in range(n_layers):
        offset_m = step_m * (li + 1)
        layer_pos.append(base_p + offset_m * base_n)
        layer_tris.append(local_tris + li * n_v)

    shell_prim: dict[str, Any] = {
        "name": "FurCards_Shells",
        "positions": np.concatenate(layer_pos, axis=0),
        "normals": np.tile(base_n.astype(np.float32), (n_layers, 1)),
        "uvs": np.tile(base_uv, (n_layers, 1)),
        "tangents": np.tile(base_tan, (n_layers, 1)),
        "triangles": np.concatenate(layer_tris, axis=0),
    }
    if joints_0 is not None and weights_0 is not None:
        shell_prim["joints_0"] = np.tile(joints_0[used_verts], (n_layers, 1)).astype(np.uint16)
        shell_prim["weights_0"] = np.tile(weights_0[used_verts], (n_layers, 1)).astype(np.float32)
    total_shell_tris = int(len(shell_prim["triangles"]))
    return shell_prim, n_layers, total_shell_tris


def generate_fur_cards(
    character_fur: dict[str, Any],
    fur_lib: FurLibrary,
    materials: MaterialRegistry,
    base: BasePackage,
    pos_yup: np.ndarray,
    nrm_yup: np.ndarray,
    body_triangles: np.ndarray,
    *,
    joints_0: np.ndarray | None = None,
    weights_0: np.ndarray | None = None,
    platform: str = "desktop_glb",
    tier: str | None = None,
    export_scale: float = 1.0,
) -> FurCardBuildResult | None:
    """Generate platform-budgeted fur-card (and optional shell) GLB primitives
    whenever ``character_fur`` defines ``profile``."""
    profile = fur_lib.profile_for(character_fur)
    if profile is None:
        return None

    profile_id = str(profile["profile"])
    budget = resolve_fur_budget(fur_lib, platform=platform, tier=tier)
    reg_params = _effective_region_params(profile, character_fur)

    n_body = min(int(base.body_end), len(pos_yup))
    vert_regions = _classify_body_vertices_to_fur_regions(base, pos_yup)

    # Resolve dominant coat root/tip/pattern for procedural card texture & sheen tint
    rep_reg = reg_params.get("ruff") or reg_params.get("torso.back") or next(iter(reg_params.values()))
    rep_col = rep_reg.get("colour") or {}
    root_hex = str(rep_col.get("root") or "#4c3520")
    tip_hex = str(rep_col.get("tip") or "#c39a68")
    pattern = str(rep_col.get("pattern") or "agouti")

    fur_png = build_fur_card_texture_png(root_hex, tip_hex, pattern)
    fur_mat_rec = materials.get("fur_card")
    fur_mat_spec = build_gltf_material_spec(
        fur_mat_rec,
        name="fur_card",
        base_color_hex=tip_hex,
        sheen_tint_hex=tip_hex,
        base_color_png=fur_png,
    )
    # Guardrail: rim_fuzz is engine-only and disabled by default on GLB export
    fur_mat_spec.pop("rim_fuzz", None)

    # Optionally build compact short-zone shells on desktop_glb within budget
    shell_prim = None
    shell_layers = 0
    shell_tris = 0
    if budget.shells_enabled and budget.draw_calls_max >= 2:
        shell_cap = min(budget.fur_tris_max // 5, 4500)
        belly_len = float((reg_params.get("torso.front") or rep_reg)["length_m"]) * float(export_scale)
        shell_prim, shell_layers, shell_tris = _build_short_zone_shells(
            pos_yup,
            nrm_yup,
            body_triangles,
            vert_regions,
            joints_0,
            weights_0,
            max_tris=shell_cap,
            max_layers=budget.shell_layers_max,
            shell_height_m=belly_len * 0.25,
        )

    # Allocate remaining triangle budget to fur cards
    avail_card_tris = max(budget.fur_tris_max - shell_tris, 0)
    max_cards_budget = avail_card_tris // max(budget.tris_per_card, 1)

    # Candidate vertices: regions with density > 0.05 and length_m >= 0.015 (skip texture-only muzzle/paws)
    texture_only_regions = frozenset({"muzzle", "hands", "feet", "ears.inner"})
    cand_indices: list[int] = []
    cand_weights: list[float] = []
    cand_lengths: list[float] = []
    cand_widths: list[float] = []
    cand_curls: list[float] = []
    sampled_regions_set: set[str] = set()

    scale_f = max(float(export_scale), 0.1)
    for vi in range(n_body):
        reg = vert_regions[vi]
        if reg in texture_only_regions:
            continue
        rp = reg_params.get(reg)
        if rp is None or rp["density"] <= 0.05 or rp["length_m"] < 0.015:
            continue
        # Prioritize silhouette-critical zones (ruff, torso.back, scalp, cheeks)
        zone_boost = 1.6 if reg in ("ruff", "cheeks", "scalp") else (1.25 if reg == "torso.back" else 1.0)
        cand_indices.append(vi)
        cand_weights.append(rp["density"] * zone_boost)
        length_scaled = float(np.clip(rp["length_m"] * scale_f, 0.015, 0.22))
        clump = float(np.clip(rp["clump"], 0.1, 1.0))
        width_scaled = float(np.clip(length_scaled * (0.28 + 0.25 * clump), 0.008, 0.065))
        cand_lengths.append(length_scaled)
        cand_widths.append(width_scaled)
        cand_curls.append(float(np.clip(rp["curl"], 0.0, 1.0)))

    # Deterministic weighted selection capped strictly at max_cards_budget
    # Target a crisp, fast default card count (up to ~1,800 cards on desktop_glb, scaling
    # proportionally down on tighter mobile/SL budgets) while never exceeding max_cards_budget.
    target_cards = min(max_cards_budget, len(cand_indices), 1800)
    if target_cards <= 0:
        return None

    seed_bytes = hashlib.sha256(f"{profile_id}:{platform}:{budget.tier}".encode("utf-8")).digest()
    rng = np.random.default_rng(int.from_bytes(seed_bytes[:8], "little"))
    w_arr = np.asarray(cand_weights, dtype=np.float64)
    probs = w_arr / float(w_arr.sum())
    chosen_local = np.sort(rng.choice(len(cand_indices), size=target_cards, replace=False, p=probs))

    chosen_verts = np.array([cand_indices[i] for i in chosen_local], dtype=np.int64)
    for vi in chosen_verts:
        sampled_regions_set.add(vert_regions[int(vi)])

    len_arr = np.array([cand_lengths[i] for i in chosen_local], dtype=np.float64)
    wid_arr = np.array([cand_widths[i] for i in chosen_local], dtype=np.float64)
    curl_arr = np.array([cand_curls[i] for i in chosen_local], dtype=np.float64)

    # Subtle deterministic length variation (+/- 15%)
    jitter = 0.85 + 0.30 * rng.random(target_cards)
    len_arr = len_arr * jitter

    card_prim = _build_card_ribbons_vectorized(
        pos_yup[chosen_verts],
        nrm_yup[chosen_verts],
        len_arr,
        wid_arr,
        curl_arr,
        joints_0[chosen_verts] if joints_0 is not None else None,
        weights_0[chosen_verts] if weights_0 is not None else None,
        segments=budget.card_segments,
    )
    card_prim["name"] = "FurCards"
    card_tris = int(len(card_prim["triangles"]))

    prims: list[dict[str, Any]] = [card_prim]
    if shell_prim is not None:
        prims.append(shell_prim)

    total_tris = card_tris + shell_tris
    draw_calls = len(prims)
    assert total_tris <= budget.fur_tris_max, (
        f"fur triangles {total_tris} exceeded budget {budget.fur_tris_max}"
    )
    assert draw_calls <= budget.draw_calls_max, (
        f"fur draw calls {draw_calls} exceeded budget {budget.draw_calls_max}"
    )

    return FurCardBuildResult(
        primitives=prims,
        material_spec=fur_mat_spec,
        budget=budget,
        card_count=int(target_cards),
        card_triangles=card_tris,
        shell_layers=shell_layers,
        shell_triangles=shell_tris,
        total_triangles=total_tris,
        draw_calls=draw_calls,
        profile_id=profile_id,
        regions_sampled=sorted(sampled_regions_set),
    )
