"""Procedural markings & L0-L3 PBR UV texture compositor (MARKINGS.md + MATERIALS.md).

Pure stdlib + NumPy + Pillow implementation (zero Blender / ``bpy`` runtime
dependency). Evaluates a character's calibrated ``materials`` and ``fur``
assignments onto the canonical base UV layout (``[0, 1]`` single tile, glTF
upper-left ``TEXCOORD_0`` convention) and emits embedded PNG bytes for:

- ``baseColorTexture`` (8-bit sRGB RGB)
- ``metallicRoughnessTexture`` (8-bit linear RGB: R=occlusion=255, G=roughness, B=metallic=0)
- ``normalTexture`` (8-bit linear RGB, OpenGL ``+Y`` tangent-space normal map)
- ``eye`` iris + pupil ``baseColorTexture`` (``round``, ``vertical_slit``, ``horizontal``)

Because the UV atlas is rasterized strictly from the static neutral
:class:`~core.bases.BasePackage` (``base.positions``, ``base.uvs``,
``base.uv_triangles``, ``base.vertex_regions``), all baked textures live in UV
space and deform cleanly with arbitrary slider morphs without swimming or
re-projection (MARKINGS.md §1 & §3).
"""

from __future__ import annotations

import colorsys
import io
import json
import math
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, TypeVar

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .bases import BasePackage
from .fur import FurLibrary
from .materials import MaterialRecord, MaterialRegistry, is_hex_color, srgb_hex_to_rgb01

DEFAULT_TEXTURE_SIZE = 512

_ATLAS_CACHE_MAX = 8
_EYE_CACHE_MAX = 64
_SURFACE_CACHE_MAX = 16
_NORMAL_CACHE_MAX = 16

_K = TypeVar("_K")
_V = TypeVar("_V")


def _lru_get(cache: OrderedDict[_K, _V], key: _K) -> _V | None:
    val = cache.get(key)
    if val is not None:
        cache.move_to_end(key)
    return val


def _lru_set(cache: OrderedDict[_K, _V], key: _K, value: _V, maxsize: int) -> None:
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > maxsize:
        cache.popitem(last=False)


# ---------------------------------------------------------------------------
# Cached canonical UV atlas (24-bit face ID + barycentric interpolation)
# ---------------------------------------------------------------------------


@dataclass
class UVAtlas:
    """Static canonical 3D & anatomical-region fields rasterized in UV space."""

    base_id: str
    size: int
    valid_mask: np.ndarray                 # (S, S) bool
    valid_ys: np.ndarray                   # (K,) intp
    valid_xs: np.ndarray                   # (K,) intp
    pos3d: np.ndarray                      # (K, 3) float32 canonical metres [x, y(+fwd), z(+up)]
    nrm3d: np.ndarray                      # (K, 3) float32 canonical unit normal
    region_names: tuple[str, ...]
    region_weights: np.ndarray             # (K, R) float32 in [0, 1]
    gutter_ys: np.ndarray                  # (G,) intp border bleed target rows
    gutter_xs: np.ndarray                  # (G,) intp border bleed target cols
    gutter_src_ys: np.ndarray              # (G,) intp nearest valid source rows
    gutter_src_xs: np.ndarray              # (G,) intp nearest valid source cols
    _region_mask_cache: dict[str | tuple[int, ...], np.ndarray] = field(
        default_factory=dict, repr=False, compare=False
    )
    _region_bbox_cache: dict[int, tuple[int, int, int, int] | None] = field(
        default_factory=dict, repr=False, compare=False
    )

    def _mask_bbox(self, mask: np.ndarray) -> tuple[int, int, int, int] | None:
        key = id(mask)
        if key in self._region_bbox_cache:
            return self._region_bbox_cache[key]
        nz_y = np.flatnonzero(mask.any(axis=1))
        if len(nz_y) == 0:
            bbox = None
        else:
            nz_x = np.flatnonzero(mask.any(axis=0))
            bbox = (int(nz_y[0]), int(nz_y[-1]) + 1, int(nz_x[0]), int(nz_x[-1]) + 1)
        self._region_bbox_cache[key] = bbox
        return bbox

    def region_mask_2d(self, regions: list[str] | None) -> np.ndarray:
        """Return a smooth, read-only ``(S, S)`` float32 mask in ``[0, 1]`` for ``regions``."""
        if not regions or "all" in regions:
            cache_key: str | tuple[int, ...] = "all"
            cached = self._region_mask_cache.get(cache_key)
            if cached is not None:
                return cached
            out = np.zeros((self.size, self.size), dtype=np.float32)
            out[self.valid_ys, self.valid_xs] = 1.0
            if self.size >= 128:
                img = Image.fromarray((out * 255.0).astype(np.uint8), "L")
                img = img.filter(ImageFilter.GaussianBlur(max(1.0, self.size / 512.0)))
                out = np.asarray(img, dtype=np.float32) / 255.0
            out.setflags(write=False)
            self._region_mask_cache[cache_key] = out
            return out

        cols: list[int] = []
        for token in regions:
            if token.endswith(".*"):
                pfx = token[:-1]
                cols.extend(i for i, nm in enumerate(self.region_names) if nm.startswith(pfx))
            elif token in self.region_names:
                cols.append(self.region_names.index(token))
        norm_cols = tuple(sorted(set(cols)))
        cached = self._region_mask_cache.get(norm_cols)
        if cached is not None:
            return cached

        out = np.zeros((self.size, self.size), dtype=np.float32)
        if not norm_cols:
            out.setflags(write=False)
            self._region_mask_cache[norm_cols] = out
            return out

        weights = np.clip(self.region_weights[:, list(norm_cols)].max(axis=1), 0.0, 1.0)
        out[self.valid_ys, self.valid_xs] = weights
        if self.size >= 128:
            blurred = _gaussian_blur_mask(out, max(1.2, self.size / 384.0))
            out = np.where(self.valid_mask, np.maximum(out * 0.65, blurred), blurred * 0.5)
        out = np.clip(out, 0.0, 1.0)
        out.setflags(write=False)
        self._region_mask_cache[norm_cols] = out
        return out

    def bleed_gutter(self, arr: np.ndarray) -> np.ndarray:
        """Copy nearest valid island texels into a 4-px UV seam gutter."""
        if len(self.gutter_ys):
            arr[self.gutter_ys, self.gutter_xs] = arr[self.gutter_src_ys, self.gutter_src_xs]
        return arr


_ATLAS_CACHE: OrderedDict[tuple[str, int], UVAtlas] = OrderedDict()


def _gaussian_blur_mask(arr: np.ndarray, radius: float) -> np.ndarray:
    """Apply PIL GaussianBlur to a ``[0, 1]`` float32 mask, cropping to its non-zero bbox."""
    h, w = arr.shape
    nz_y = np.flatnonzero(arr.any(axis=1))
    if len(nz_y) == 0:
        return np.zeros_like(arr)
    nz_x = np.flatnonzero(arr.any(axis=0))
    pad = int(math.ceil(radius * 3.0)) + 2
    y0 = max(0, int(nz_y[0]) - pad)
    y1 = min(h, int(nz_y[-1]) + 1 + pad)
    x0 = max(0, int(nz_x[0]) - pad)
    x1 = min(w, int(nz_x[-1]) + 1 + pad)
    if y0 == 0 and y1 == h and x0 == 0 and x1 == w:
        img = Image.fromarray((arr * 255.0).astype(np.uint8), "L")
        img = img.filter(ImageFilter.GaussianBlur(radius))
        return np.asarray(img, dtype=np.float32) / np.float32(255.0)
    sub = arr[y0:y1, x0:x1]
    img = Image.fromarray((sub * 255.0).astype(np.uint8), "L")
    img = img.filter(ImageFilter.GaussianBlur(radius))
    out = np.zeros_like(arr)
    out[y0:y1, x0:x1] = np.asarray(img, dtype=np.float32) / np.float32(255.0)
    return out


def _compute_vertex_normals(positions: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    tris = positions[triangles]
    fn = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    flat_v = triangles.ravel()
    n_verts = len(positions)
    vn = np.empty((n_verts, 3), dtype=np.float64)
    for ax in range(3):
        vn[:, ax] = np.bincount(flat_v, weights=np.repeat(fn[:, ax], 3), minlength=n_verts)
    ln = np.linalg.norm(vn, axis=1, keepdims=True)
    unit = np.divide(vn, ln, out=np.zeros_like(vn), where=ln > 1e-12)
    tri_centers = tris.mean(axis=1)
    mesh_center = tri_centers.mean(axis=0)
    if float(np.einsum("ij,ij->i", tri_centers - mesh_center, fn).sum()) < 0.0:
        unit = -unit
    return unit.astype(np.float32)


def _rasterize_uv_triangles(
    tri_uv: np.ndarray, size: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Vectorized NumPy bounding-box rasterizer returning ``(fidx, a0, a1, b0, b1)``.

    Unoccupied pixels in ``fidx`` are set to ``-1``; occupied pixels store the
    highest-index covering triangle. Also returns per-triangle affine barycentric
    coefficients ``(a0, a1, b0, b1)`` so callers do not recompute them.
    """
    n_tris = len(tri_uv)
    fidx = np.full((size, size), -1, dtype=np.int32)
    zeros = np.zeros(n_tris, dtype=np.float32)
    if n_tris == 0:
        return fidx, zeros, zeros, zeros, zeros

    x0 = tri_uv[:, 0, 0]
    y0 = tri_uv[:, 0, 1]
    e01x = tri_uv[:, 1, 0] - x0
    e01y = tri_uv[:, 1, 1] - y0
    e02x = tri_uv[:, 2, 0] - x0
    e02y = tri_uv[:, 2, 1] - y0
    det = e01x * e02y - e01y * e02x

    inv_det_all = np.divide(
        np.float32(1.0), det, out=np.zeros_like(det), where=np.abs(det) > 1e-8
    ).astype(np.float32)
    a0_all = (e02y * inv_det_all).astype(np.float32)
    a1_all = (-e02x * inv_det_all).astype(np.float32)
    b0_all = (-e01y * inv_det_all).astype(np.float32)
    b1_all = (e01x * inv_det_all).astype(np.float32)

    min_x = np.maximum(0, np.floor(tri_uv[:, :, 0].min(axis=1)).astype(np.int32))
    max_x = np.minimum(size - 1, np.ceil(tri_uv[:, :, 0].max(axis=1)).astype(np.int32))
    min_y = np.maximum(0, np.floor(tri_uv[:, :, 1].min(axis=1)).astype(np.int32))
    max_y = np.minimum(size - 1, np.ceil(tri_uv[:, :, 1].max(axis=1)).astype(np.int32))

    bw = max_x - min_x + 1
    bh = max_y - min_y + 1
    active = (bw > 0) & (bh > 0) & (np.abs(det) > 1e-8)
    tri_ids = np.nonzero(active)[0].astype(np.int32)
    if len(tri_ids) == 0:
        return fidx, a0_all, a1_all, b0_all, b1_all

    a0 = a0_all[tri_ids]
    a1 = a1_all[tri_ids]
    b0 = b0_all[tri_ids]
    b1 = b1_all[tri_ids]

    bw_a = bw[tri_ids]
    bh_a = bh[tri_ids]
    min_x_a = min_x[tri_ids]
    min_y_a = min_y[tri_ids]
    dx0 = min_x_a.astype(np.float32) + np.float32(0.5) - x0[tri_ids]
    dy0 = min_y_a.astype(np.float32) + np.float32(0.5) - y0[tri_ids]
    u0 = dx0 * a0 + dy0 * a1
    v0 = dx0 * b0 + dy0 * b1

    eps_f = np.float32(1e-4)
    one_plus_eps = np.float32(1.0 + 1e-4)
    done = np.zeros(len(tri_ids), dtype=bool)

    for cap_w, cap_h in (
        (2, 2),
        (3, 3),
        (4, 4),
        (6, 6),
        (8, 8),
        (12, 6),
        (6, 12),
        (12, 12),
        (16, 16),
        (24, 12),
        (12, 24),
        (24, 24),
        (32, 32),
    ):
        sel = (~done) & (bw_a <= cap_w) & (bh_a <= cap_h)
        if not np.any(sel):
            continue
        done |= sel
        idx = np.nonzero(sel)[0]
        gw = np.arange(cap_w, dtype=np.float32)
        gh = np.arange(cap_h, dtype=np.float32)
        gwi = np.arange(cap_w, dtype=np.int32)
        ghi = np.arange(cap_h, dtype=np.int32)
        u = (u0[idx, None] + a1[idx, None] * gh[None, :])[:, :, None] + (
            a0[idx, None] * gw[None, :]
        )[:, None, :]
        v = (v0[idx, None] + b1[idx, None] * gh[None, :])[:, :, None] + (
            b0[idx, None] * gw[None, :]
        )[:, None, :]
        inside = (u >= -eps_f) & (v >= -eps_f) & (u + v <= one_plus_eps)
        ti, ly, lx = np.nonzero(inside)
        if len(ti):
            py = min_y_a[idx[ti]] + ghi[ly]
            px = min_x_a[idx[ti]] + gwi[lx]
            inb = (py < size) & (px < size)
            py_in = py[inb]
            px_in = px[inb]
            fidx[py_in, px_in] = np.maximum(fidx[py_in, px_in], tri_ids[idx[ti[inb]]])

    rem = np.nonzero(~done)[0]
    for i in rem:
        w = int(bw_a[i])
        h = int(bh_a[i])
        mx = int(min_x_a[i])
        my = int(min_y_a[i])
        gx = np.arange(w, dtype=np.float32)[None, :]
        gy = np.arange(h, dtype=np.float32)[:, None]
        u = u0[i] + a0[i] * gx + a1[i] * gy
        v = v0[i] + b0[i] * gx + b1[i] * gy
        inside = (u >= -eps_f) & (v >= -eps_f) & (u + v <= one_plus_eps)
        if np.any(inside):
            sub = fidx[my : my + h, mx : mx + w]
            sub[inside] = np.maximum(sub[inside], tri_ids[i])

    return fidx, a0_all, a1_all, b0_all, b1_all


def _compute_gutter_frontier(
    valid_mask: np.ndarray,
    valid_ys: np.ndarray,
    valid_xs: np.ndarray,
    steps: int = 4,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Propagate nearest valid UV island texels outward via ``steps``-pass frontier expansion."""
    size = valid_mask.shape[0]
    src_y = np.full((size, size), -1, dtype=np.int32)
    src_x = np.full((size, size), -1, dtype=np.int32)
    src_y[valid_ys, valid_xs] = valid_ys
    src_x[valid_ys, valid_xs] = valid_xs
    filled = valid_mask.copy()

    # Seed frontier with boundary valid pixels (those with at least one invalid 8-neighbor)
    boundary = valid_mask.copy()
    if size > 2:
        interior = (
            valid_mask[1:-1, 1:-1]
            & valid_mask[:-2, 1:-1]
            & valid_mask[2:, 1:-1]
            & valid_mask[1:-1, :-2]
            & valid_mask[1:-1, 2:]
            & valid_mask[:-2, :-2]
            & valid_mask[:-2, 2:]
            & valid_mask[2:, :-2]
            & valid_mask[2:, 2:]
        )
        boundary[1:-1, 1:-1] &= ~interior
    fy, fx = np.nonzero(boundary)

    offsets = ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1))
    for _ in range(steps):
        if len(fy) == 0:
            break
        cur_src_y = src_y[fy, fx]
        cur_src_x = src_x[fy, fx]
        next_ys: list[np.ndarray] = []
        next_xs: list[np.ndarray] = []
        for dy, dx in offsets:
            ny = fy + dy
            nx = fx + dx
            inb = (ny >= 0) & (ny < size) & (nx >= 0) & (nx < size)
            if not np.any(inb):
                continue
            ny_in = ny[inb]
            nx_in = nx[inb]
            unfilled = ~filled[ny_in, nx_in]
            if np.any(unfilled):
                uy = ny_in[unfilled]
                ux = nx_in[unfilled]
                src_y[uy, ux] = cur_src_y[inb][unfilled]
                src_x[uy, ux] = cur_src_x[inb][unfilled]
                filled[uy, ux] = True
                next_ys.append(uy)
                next_xs.append(ux)
        if not next_ys:
            break
        fy = np.concatenate(next_ys)
        fx = np.concatenate(next_xs)

    gutter_mask = filled & (~valid_mask)
    g_ys, g_xs = np.nonzero(gutter_mask)
    return g_ys, g_xs, src_y[g_ys, g_xs], src_x[g_ys, g_xs]


def get_uv_atlas(base: BasePackage, size: int = DEFAULT_TEXTURE_SIZE) -> UVAtlas:
    """Build (or retrieve cached) UV-space canonical field atlas for ``base``."""
    key = (base.id, int(size))
    cached = _lru_get(_ATLAS_CACHE, key)
    if cached is not None:
        return cached
    if not base.has_uvs or base.uvs is None or base.uv_triangles is None:
        raise ValueError(f"base {base.id!r} carries no UV coordinates")

    if "body" in base.face_group_names:
        fmask = base.face_group_mask("body")
    else:
        fmask = base.body_face_mask

    tris = base.triangles[fmask]
    uv_tris = base.uv_triangles[fmask]
    v_normals = _compute_vertex_normals(base.positions, tris)

    # Rasterize triangle index image in exact glTF TEXCOORD_0 pixel coords:
    # (0, 0) = upper-left pixel (x=0, y=0), (1, 1) = lower-right pixel (x=S-1, y=S-1).
    uv_px = (base.uvs * float(size - 1)).astype(np.float32)
    tri_uv = uv_px[uv_tris]

    fidx, a0_t, a1_t, b0_t, b1_t = _rasterize_uv_triangles(tri_uv, size)
    valid_mask = fidx >= 0
    valid_ys, valid_xs = np.nonzero(valid_mask)
    f_hit = fidx[valid_ys, valid_xs]

    # Compute barycentric coordinates using precomputed per-triangle affine coefficients
    dx_h = valid_xs.astype(np.float32) - tri_uv[f_hit, 0, 0]
    dy_h = valid_ys.astype(np.float32) - tri_uv[f_hit, 0, 1]
    w1 = np.clip(dx_h * a0_t[f_hit] + dy_h * a1_t[f_hit], 0.0, 1.0)
    w2 = np.clip(dx_h * b0_t[f_hit] + dy_h * b1_t[f_hit], 0.0, 1.0)
    w0 = np.clip(np.float32(1.0) - w1 - w2, 0.0, 1.0)
    wsum = np.maximum(w0 + w1 + w2, np.float32(1e-8))
    inv_wsum = np.float32(1.0) / wsum
    w0 *= inv_wsum
    w1 *= inv_wsum
    w2 *= inv_wsum

    v_hit = tris[f_hit]
    v0_idx = v_hit[:, 0]
    v1_idx = v_hit[:, 1]
    v2_idx = v_hit[:, 2]

    pos_f32 = np.asarray(base.positions, dtype=np.float32)
    pos3d = pos_f32[v0_idx]
    pos3d *= w0[:, None]
    pos3d += pos_f32[v1_idx] * w1[:, None]
    pos3d += pos_f32[v2_idx] * w2[:, None]

    nrm3d = v_normals[v0_idx]
    nrm3d *= w0[:, None]
    nrm3d += v_normals[v1_idx] * w1[:, None]
    nrm3d += v_normals[v2_idx] * w2[:, None]
    nlen = np.linalg.norm(nrm3d, axis=1, keepdims=True)
    np.divide(nrm3d, nlen, out=nrm3d, where=nlen > 1e-8)

    if base.vertex_regions is not None and len(base.region_names):
        vr = np.asarray(base.vertex_regions, dtype=np.float32)
        tri_vr0 = vr[tris[:, 0]]
        tri_mixed = ~(
            np.all(tri_vr0 == vr[tris[:, 1]], axis=1)
            & np.all(tri_vr0 == vr[tris[:, 2]], axis=1)
        )
        region_weights = vr[v0_idx]
        mixed_hit = np.flatnonzero(tri_mixed[f_hit])
        if len(mixed_hit):
            m0 = v0_idx[mixed_hit]
            m1 = v1_idx[mixed_hit]
            m2 = v2_idx[mixed_hit]
            region_weights[mixed_hit] = (
                w0[mixed_hit, None] * vr[m0]
                + w1[mixed_hit, None] * vr[m1]
                + w2[mixed_hit, None] * vr[m2]
            )
        region_names = base.region_names
    else:
        region_weights = np.zeros((len(valid_ys), 0), dtype=np.float32)
        region_names = ()

    # Precompute 4-pixel seam gutter propagation indices so UV island borders
    # never bleed background texels under bilinear filtering.
    g_ys, g_xs, g_src_ys, g_src_xs = _compute_gutter_frontier(
        valid_mask, valid_ys, valid_xs, steps=4
    )
    atlas = UVAtlas(
        base_id=base.id,
        size=size,
        valid_mask=valid_mask,
        valid_ys=valid_ys,
        valid_xs=valid_xs,
        pos3d=pos3d,
        nrm3d=nrm3d,
        region_names=region_names,
        region_weights=region_weights,
        gutter_ys=g_ys,
        gutter_xs=g_xs,
        gutter_src_ys=g_src_ys,
        gutter_src_xs=g_src_xs,
    )
    _lru_set(_ATLAS_CACHE, key, atlas, _ATLAS_CACHE_MAX)
    return atlas


# ---------------------------------------------------------------------------
# Ported procedural generators (markings-lab/generate_markings.py + MARKINGS.md)
# ---------------------------------------------------------------------------


_UNIT_CIRCLE_14_ANGLES = np.linspace(0.0, 2.0 * math.pi, 14, endpoint=False)
_UNIT_CIRCLE_14_COS = np.cos(_UNIT_CIRCLE_14_ANGLES)
_UNIT_CIRCLE_14_SIN = np.sin(_UNIT_CIRCLE_14_ANGLES)


def _ellipse_poly(
    cx: float, cy: float, rx: float, ry: float, rot_deg: float = 0.0, n: int = 14
) -> list[tuple[float, float]]:
    if n == 14:
        ca_u, sa_u = _UNIT_CIRCLE_14_COS, _UNIT_CIRCLE_14_SIN
    else:
        a = np.linspace(0.0, 2.0 * math.pi, n, endpoint=False)
        ca_u, sa_u = np.cos(a), np.sin(a)
    x = rx * ca_u
    y = ry * sa_u
    if rot_deg:
        r = math.radians(rot_deg)
        cr, sr = math.cos(r), math.sin(r)
        xr = x * cr - y * sr + cx
        yr = x * sr + y * cr + cy
    else:
        xr = x + cx
        yr = y + cy
    return list(zip(xr.tolist(), yr.tolist()))


def gen_stripes(params: dict[str, Any], size: int = DEFAULT_TEXTURE_SIZE) -> np.ndarray:
    """Procedural tiger-style branching stripes or horizontal barring in ``[0, 1]``."""
    seed = int(params.get("seed", 1))
    rng = np.random.default_rng(seed)
    orientation = str(params.get("orientation", "dorsal"))
    scale = size / 1024.0

    if orientation == "horizontal":
        # Barred plumage / limb barring (e.g. Thatch ventral barring)
        freq = float(params.get("freq", params.get("count", 18.0)))
        duty = float(params.get("duty", 0.4))
        warp_amp = float(params.get("warp_amp", 0.12))
        u = np.linspace(0.0, 1.0, size, dtype=np.float32)[None, :]
        v = np.linspace(0.0, 1.0, size, dtype=np.float32)[:, None]
        phase1 = float(rng.uniform(0.0, 2.0 * math.pi))
        phase2 = float(rng.uniform(0.0, 2.0 * math.pi))
        warp = warp_amp * (
            0.65 * np.sin(2.0 * math.pi * 3.0 * u + phase1)
            + 0.35 * np.sin(2.0 * math.pi * 7.0 * u + phase2)
        )
        wave = 0.5 + 0.5 * np.cos(2.0 * math.pi * freq * (v + warp / max(freq, 1.0)))
        thresh = 1.0 - np.clip(duty, 0.05, 0.95)
        mask = np.clip((wave - thresh) / max(1.0 - thresh, 1e-4), 0.0, 1.0)
        soft = float(params.get("softness", 0.25))
        if soft > 0:
            img = Image.fromarray((mask * 255.0).astype(np.uint8), "L")
            img = img.filter(ImageFilter.GaussianBlur(max(0.5, soft * 3.0 * scale)))
            mask = np.asarray(img, dtype=np.float32) / 255.0
        return mask.astype(np.float32)

    count = int(params.get("count", params.get("freq", 46)))
    width = float(params.get("width_px", 15.0)) * scale
    branch_prob = float(params.get("branch_prob", 0.4))
    img = Image.new("L", (size, size), 0)
    dr = ImageDraw.Draw(img)

    def spine_x(y: float) -> float:
        return size * 0.5 + size * 0.012 * math.sin(y / size * math.pi)

    def draw_band(
        x0: float, y0: float, side: int, length: float, w0: float, droop: float
    ) -> list[tuple[float, float]]:
        steps = 16
        pts: list[tuple[float, float]] = []
        widths: list[float] = []
        phase = float(rng.uniform(0.0, 2.0 * math.pi))
        for i in range(steps + 1):
            t = i / steps
            x = x0 + side * length * (t ** 0.92)
            y = (
                y0
                + droop * size * 0.10 * (t ** 1.6)
                + math.sin(t * 3.1 + phase) * size * 0.006
            )
            pts.append((x, y))
            widths.append(max(1.0, w0 * ((1.0 - t) ** 0.72)))
        left: list[tuple[float, float]] = []
        right: list[tuple[float, float]] = []
        for i, (x, y) in enumerate(pts):
            if i < len(pts) - 1:
                dx, dy = pts[i + 1][0] - x, pts[i + 1][1] - y
            else:
                dx, dy = x - pts[i - 1][0], y - pts[i - 1][1]
            n = math.hypot(dx, dy) or 1.0
            nx, ny = -dy / n, dx / n
            left.append((x + nx * widths[i] * 0.5, y + ny * widths[i] * 0.5))
            right.append((x - nx * widths[i] * 0.5, y - ny * widths[i] * 0.5))
        dr.polygon(left + right[::-1], fill=255)
        return pts

    ys = np.linspace(size * 0.04, size * 0.96, max(count, 2))
    for y0_raw in ys:
        y0 = float(y0_raw + rng.normal(0.0, size * 0.008))
        for side in (-1, 1):
            if rng.random() < 0.08:
                continue
            length = size * float(rng.uniform(0.28, 0.44))
            w0 = width * float(rng.uniform(0.75, 1.30))
            pts = draw_band(spine_x(y0), y0, side, length, w0, droop=float(rng.uniform(0.5, 1.0)))
            if rng.random() < branch_prob:
                bx, by = pts[len(pts) // 2]
                draw_band(
                    bx,
                    by,
                    side,
                    length * float(rng.uniform(0.35, 0.55)),
                    w0 * 0.55,
                    droop=float(rng.uniform(1.4, 2.1)),
                )

    soft = float(params.get("softness", 0.35))
    if soft > 0:
        img = img.filter(ImageFilter.GaussianBlur(max(0.5, soft * 4.0 * scale)))
    return (np.asarray(img, dtype=np.float32) / 255.0).astype(np.float32)


def gen_spots(
    params: dict[str, Any], size: int = DEFAULT_TEXTURE_SIZE, *, rosettes: bool = False
) -> np.ndarray:
    """Jittered-grid seamless spots or broken-ring rosettes in ``[0, 1]``."""
    rng = np.random.default_rng(int(params.get("seed", 1)))
    cols = int(params.get("cols", params.get("cells", 8)))
    cols = max(cols, 2)
    cell = size / float(cols)
    if "radius_px" in params:
        radius = float(params["radius_px"]) * (size / 1024.0)
    elif "radius" in params:
        radius = cell * float(params["radius"])
    else:
        radius = cell * 0.30
    density = float(params.get("density", 0.92))
    jitter = float(params.get("jitter", 0.5)) * 0.32

    img = Image.new("L", (size, size), 0)
    dr = ImageDraw.Draw(img)

    for gy in range(cols):
        for gx in range(cols):
            if rng.random() > density:
                continue
            cx = (gx + 0.5) * cell + float(rng.normal(0.0, cell * jitter))
            cy = (gy + 0.5) * cell + float(rng.normal(0.0, cell * jitter))
            r_spot = max(1.5, radius * float(rng.uniform(0.8, 1.25)))

            # Sample cell geometry once before evaluating periodic wraps
            local_polys: list[tuple[list[tuple[float, float]], int]] = []
            if not rosettes:
                ry = r_spot * float(rng.uniform(0.82, 1.0))
                local_polys.append((_ellipse_poly(0.0, 0.0, r_spot, ry), 255))
                bound_r = r_spot
            else:
                local_polys.append((_ellipse_poly(0.0, 0.0, r_spot * 0.46, r_spot * 0.46), 89))
                n = int(rng.integers(5, 8))
                a0 = float(rng.uniform(0.0, 2.0 * math.pi))
                for j in range(n):
                    if rng.random() < 0.15:
                        continue
                    a = a0 + 2.0 * math.pi * j / n + float(rng.normal(0.0, 0.12))
                    bx = 0.74 * r_spot * math.cos(a)
                    by = 0.74 * r_spot * math.sin(a)
                    local_polys.append(
                        (
                            _ellipse_poly(
                                bx, by, r_spot * 0.36, r_spot * 0.22, rot_deg=math.degrees(a) + 90.0
                            ),
                            255,
                        )
                    )
                bound_r = r_spot * 1.15

            valid_dx = [dx for dx in (-size, 0, size) if cx + dx + bound_r >= 0.0 and cx + dx - bound_r <= size]
            valid_dy = [dy for dy in (-size, 0, size) if cy + dy + bound_r >= 0.0 and cy + dy - bound_r <= size]
            for dx in valid_dx:
                ox = cx + dx
                for dy in valid_dy:
                    oy = cy + dy
                    for pts, fill_val in local_polys:
                        dr.polygon([(px + ox, py + oy) for px, py in pts], fill=fill_val)

    soft = float(params.get("softness", 0.3))
    if soft > 0:
        img = img.filter(ImageFilter.GaussianBlur(max(0.5, soft * 3.0 * (size / 1024.0))))
    return (np.asarray(img, dtype=np.float32) / 255.0).astype(np.float32)


def _smoothstep(edge0: float | np.ndarray, edge1: float | np.ndarray, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - edge0) / np.maximum(edge1 - edge0, 1e-6), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def gen_countershade(params: dict[str, Any], atlas: UVAtlas) -> np.ndarray:
    """Smooth ventral/dorsal countershading field in UV space."""
    softness = float(params.get("softness", 0.35))
    ny = atlas.nrm3d[:, 1]
    # Positive ny = anterior/ventral on biped canonical frame; negative ny = dorsal
    w = _smoothstep(-0.15 - softness * 0.3, 0.55 + softness * 0.3, ny)
    out = np.zeros((atlas.size, atlas.size), dtype=np.float32)
    out[atlas.valid_ys, atlas.valid_xs] = w
    if softness > 0:
        img = Image.fromarray((out * 255.0).astype(np.uint8), "L")
        img = img.filter(ImageFilter.GaussianBlur(max(1.0, softness * 6.0 * (atlas.size / 512.0))))
        out = np.asarray(img, dtype=np.float32) / 255.0
    return np.clip(out, 0.0, 1.0)


def gen_saddle(params: dict[str, Any], atlas: UVAtlas) -> np.ndarray:
    """Smooth dorsal saddle mask in UV space."""
    softness = float(params.get("softness", 0.35))
    ny = atlas.nrm3d[:, 1]
    z = atlas.pos3d[:, 2]
    dorsal = _smoothstep(-0.05, 0.55 + softness * 0.25, -ny)
    height = _smoothstep(-0.12, 0.12, z)
    w = dorsal * height
    out = np.zeros((atlas.size, atlas.size), dtype=np.float32)
    out[atlas.valid_ys, atlas.valid_xs] = w
    if softness > 0:
        img = Image.fromarray((out * 255.0).astype(np.uint8), "L")
        img = img.filter(ImageFilter.GaussianBlur(max(1.0, softness * 5.0 * (atlas.size / 512.0))))
        out = np.asarray(img, dtype=np.float32) / 255.0
    return np.clip(out, 0.0, 1.0)


# ---------------------------------------------------------------------------
# Species preset markings & UV-transform decals
# ---------------------------------------------------------------------------


def eval_preset_marking(preset_id: str, atlas: UVAtlas, region_mask: np.ndarray) -> np.ndarray:
    """Evaluate a named species marking preset onto the static canonical UV atlas."""
    x = np.abs(atlas.pos3d[:, 0])
    y = atlas.pos3d[:, 1]
    z = atlas.pos3d[:, 2]
    ny = atlas.nrm3d[:, 1]
    w = np.ones(len(x), dtype=np.float32)

    if preset_id == "marking.badger.eye_stripe":
        # Two symmetrical black bands passing from upper snout over eyes to ears
        band = 1.0 - _smoothstep(0.014, 0.032, np.abs(x - 0.034))
        z_gate = _smoothstep(0.64, 0.67, z) * (1.0 - _smoothstep(0.79, 0.83, z))
        y_gate = _smoothstep(-0.06, 0.02, y)
        w = band * z_gate * y_gate
    elif preset_id == "marking.badger.head_ground":
        w = _smoothstep(0.60, 0.64, z)
    elif preset_id == "marking.badger.ventral_dark":
        ventral_or_limb = np.maximum(_smoothstep(-0.05, 0.25, ny), _smoothstep(0.11, 0.16, x))
        limb_low = np.maximum(ventral_or_limb, 1.0 - _smoothstep(-0.05, 0.12, z))
        w = limb_low
    elif preset_id == "marking.bear.chest_crescent":
        # Classic moon-bear V-chevron crescent across upper pectoral chest
        v_target = 0.38 + 0.55 * x
        chevron = 1.0 - _smoothstep(0.022, 0.052, np.abs(z - v_target))
        width_gate = 1.0 - _smoothstep(0.095, 0.135, x)
        front_gate = _smoothstep(0.02, 0.08, y) * _smoothstep(0.10, 0.35, ny)
        w = chevron * width_gate * front_gate
    elif preset_id == "marking.bear.muzzle_tan":
        w = (1.0 - _smoothstep(0.025, 0.055, x)) * _smoothstep(0.04, 0.09, y) * (
            1.0 - _smoothstep(0.70, 0.73, z)
        )
    elif preset_id == "marking.fennec.tear_stripe":
        line = 1.0 - _smoothstep(0.005, 0.013, np.abs(x - 0.020))
        z_gate = _smoothstep(0.65, 0.67, z) * (1.0 - _smoothstep(0.71, 0.725, z))
        w = line * z_gate * _smoothstep(0.04, 0.08, y)
    elif preset_id == "marking.saint_bernard.face_mask":
        # Dark orbital mask sparing central white nasal blaze
        orbital = _smoothstep(0.016, 0.028, x) * _smoothstep(0.66, 0.69, z)
        ear_back = _smoothstep(0.05, 0.08, x) * _smoothstep(0.68, 0.72, z)
        w = np.maximum(orbital, ear_back)
    elif preset_id == "marking.saint_bernard.mantle_white":
        # White ruff collar, chest, belly, hands/feet/forelimbs
        chest = _smoothstep(0.05, 0.30, ny)
        collar = _smoothstep(0.50, 0.55, z) * (1.0 - _smoothstep(0.62, 0.66, z))
        distal = np.maximum(_smoothstep(0.22, 0.32, x), 1.0 - _smoothstep(-0.35, -0.20, z))
        w = np.maximum(np.maximum(chest, collar), distal)
    elif preset_id == "marking.equine.blaze":
        blaze = 1.0 - _smoothstep(0.012, 0.024, x)
        z_gate = _smoothstep(0.63, 0.65, z) * (1.0 - _smoothstep(0.76, 0.79, z))
        w = blaze * z_gate * _smoothstep(0.03, 0.07, y)
    elif preset_id == "marking.equine.socks":
        low_legs = 1.0 - _smoothstep(-0.42, -0.34, z)
        fore_wrists = _smoothstep(0.28, 0.35, x) * (1.0 - _smoothstep(0.22, 0.28, z))
        w = np.maximum(low_legs, fore_wrists)
    elif preset_id == "marking.avian.throat_patch":
        gorget = (1.0 - _smoothstep(0.025, 0.050, np.abs(z - 0.50))) * (
            1.0 - _smoothstep(0.065, 0.095, x)
        )
        w = gorget * _smoothstep(0.01, 0.06, y)
    elif preset_id == "marking.serval.ear_back_bar":
        w = _smoothstep(0.715, 0.722, z) * (1.0 - _smoothstep(0.734, 0.740, z))

    out = np.zeros((atlas.size, atlas.size), dtype=np.float32)
    out[atlas.valid_ys, atlas.valid_xs] = np.clip(w, 0.0, 1.0)
    if atlas.size >= 128:
        out = _gaussian_blur_mask(out, max(0.8, atlas.size / 512.0))
    return np.clip(out * region_mask, 0.0, 1.0)


def eval_decal_stamp(
    decal_spec: dict[str, Any],
    size: int = DEFAULT_TEXTURE_SIZE,
    *,
    mirror: bool = False,
    mirror_convention: str = "shared_texel",
) -> tuple[np.ndarray, float]:
    """Evaluate a UV-transform decal stamp into a ``(S, S)`` mask + rotation angle (rad)."""
    tex_id = str(decal_spec.get("texture", "decal.generic"))
    uvt = decal_spec.get("uv_transform", {})
    pos = uvt.get("pos", [0.5, 0.5])
    scale = uvt.get("scale", [0.08, 0.08])
    rot_deg = float(uvt.get("rot_deg", 0.0))
    rot_rad = math.radians(rot_deg)

    u_grid = np.linspace(0.0, 1.0, size, dtype=np.float32)[None, :]
    v_grid = np.linspace(0.0, 1.0, size, dtype=np.float32)[:, None]

    stamps = [(float(pos[0]), float(pos[1]), rot_rad)]
    if mirror and mirror_convention != "shared_texel":
        stamps.append((1.0 - float(pos[0]), float(pos[1]), -rot_rad))

    su = max(float(scale[0]) * 0.5, 1e-4)
    sv = max(float(scale[1]) * 0.5, 1e-4)
    out = np.zeros((size, size), dtype=np.float32)

    for u0, v0, ang in stamps:
        du = u_grid - u0
        dv = v_grid - v0
        ca, sa = math.cos(-ang), math.sin(-ang)
        lu = (du * ca - dv * sa) / su
        lv = (du * sa + dv * ca) / sv

        if "scar" in tex_id:
            # Tapered claw/blade slash along local U axis with subtle jaggedness
            along = np.clip(1.0 - np.abs(lu), 0.0, 1.0)
            wiggle = 0.12 * np.sin(lu * 9.0)
            across = 1.0 - _smoothstep(0.18 * along, 0.48 * along + 0.05, np.abs(lv - wiggle))
            slash1 = across * _smoothstep(0.0, 0.18, along)
            if "claw" in tex_id:
                slash2 = (
                    1.0 - _smoothstep(0.15 * along, 0.42 * along + 0.04, np.abs(lv - 0.55 - wiggle))
                ) * _smoothstep(0.05, 0.22, along)
                slash3 = (
                    1.0 - _smoothstep(0.15 * along, 0.42 * along + 0.04, np.abs(lv + 0.55 - wiggle))
                ) * _smoothstep(0.05, 0.22, along)
                stamp = np.maximum(slash1, np.maximum(slash2, slash3))
            else:
                stamp = slash1
        else:
            # Clan/tattoo emblem: bold ring + inner chevron
            r = np.sqrt(lu * lu + lv * lv)
            ring = (1.0 - _smoothstep(0.72, 0.95, r)) * _smoothstep(0.45, 0.62, r)
            chev = (1.0 - _smoothstep(0.12, 0.25, np.abs(lv - 0.45 * np.abs(lu)))) * (
                1.0 - _smoothstep(0.55, 0.72, r)
            )
            stamp = np.maximum(ring, chev)
        out = np.maximum(out, stamp)

    return np.clip(out, 0.0, 1.0).astype(np.float32), rot_rad


def derive_scar_rgb(base_rgb: np.ndarray) -> np.ndarray:
    """Apply MATERIALS.md §3.8 scar colour rule: +15% lightness, -35% saturation."""
    # Vectorized RGB -> HLS-like lightness boost + desaturation on [0, 1] sRGB
    cmax = base_rgb.max(axis=-1, keepdims=True)
    cmin = base_rgb.min(axis=-1, keepdims=True)
    lum = 0.5 * (cmax + cmin)
    # Desaturate by 35% toward luminance, then lift lightness by 15% of headroom
    desat = lum + 0.65 * (base_rgb - lum)
    lifted = desat + 0.15 * (1.0 - desat)
    return np.clip(lifted, 0.0, 1.0).astype(np.float32)


# ---------------------------------------------------------------------------
# Procedural micro-normals & eye iris generator
# ---------------------------------------------------------------------------


def _procedural_normal_rgb(
    skin_rec: MaterialRecord,
    size: int,
    scar_mask: np.ndarray,
    scar_angle_rad: float,
) -> np.ndarray:
    """Generate an OpenGL (+Y up) tangent-space normal map ``(S, S, 3)`` uint8."""
    rng = np.random.default_rng(104729)
    strength = skin_rec.normal_strength()
    u = np.linspace(0.0, 1.0, size, dtype=np.float32)[None, :]
    v = np.linspace(0.0, 1.0, size, dtype=np.float32)[:, None]

    height = np.zeros((size, size), dtype=np.float32)
    if skin_rec.id == "skin_furred_base":
        # Fine anisotropic short-undercoat strand relief along V (FUR_SHADING.md §6.2)
        fine_noise = rng.standard_normal((size, size)).astype(np.float32)
        fine_img = Image.fromarray(np.clip((fine_noise * 0.2 + 0.5) * 255.0, 0, 255).astype(np.uint8), "L")
        # Stretch vertically along strand V direction via resize
        streaked = fine_img.resize((size, max(8, size // 6)), Image.Resampling.BILINEAR).resize(
            (size, size), Image.Resampling.BILINEAR
        )
        strands = (np.asarray(streaked, dtype=np.float32) / 255.0 - 0.5) * 2.0
        height += strands * strength * 0.55
    else:
        # Subtle isotropic skin pore micro-relief (MATERIALS.md §3.1)
        pore = rng.standard_normal((size, size)).astype(np.float32)
        pore_img = Image.fromarray(np.clip((pore * 0.25 + 0.5) * 255.0, 0, 255).astype(np.uint8), "L")
        pore_img = pore_img.filter(ImageFilter.GaussianBlur(0.8))
        pores = (np.asarray(pore_img, dtype=np.float32) / 255.0 - 0.5) * 2.0
        height += pores * strength * 0.40

    if np.any(scar_mask > 1e-3):
        ca, sa = math.cos(-scar_angle_rad), math.sin(-scar_angle_rad)
        perp = -u * sa + v * ca
        scar_ridge = scar_mask * (0.65 + 0.35 * np.sin(perp * 180.0))
        height += scar_ridge * 0.45

    # Central-difference gradients -> OpenGL tangent normal (+X right, +Y up, +Z out)
    nx = np.zeros_like(height)
    ny = np.zeros_like(height)
    nx[:, 1:-1] = (height[:, :-2] - height[:, 2:]) * np.float32(1.5)
    # PNG row increases downward (+v), OpenGL normal +Y points upward (-v)
    ny[1:-1, :] = (height[2:, :] - height[:-2, :]) * np.float32(1.5)
    inv_nlen = np.float32(1.0) / np.sqrt(nx * nx + ny * ny + np.float32(1.0))
    nx *= inv_nlen
    ny *= inv_nlen

    rgb = np.empty((size, size, 3), dtype=np.uint8)
    half_255 = np.float32(127.5)
    rgb[..., 0] = np.round(np.clip(nx * half_255 + half_255, 0.0, 255.0)).astype(np.uint8)
    rgb[..., 1] = np.round(np.clip(ny * half_255 + half_255, 0.0, 255.0)).astype(np.uint8)
    rgb[..., 2] = np.round(np.clip(inv_nlen * half_255 + half_255, 0.0, 255.0)).astype(np.uint8)
    return rgb


def _encode_png(arr_uint8: np.ndarray, mode: str = "RGB") -> bytes:
    buf = io.BytesIO()
    Image.fromarray(arr_uint8, mode=mode).save(buf, format="PNG", optimize=False, compress_level=4)
    return buf.getvalue()


_EYE_CACHE: OrderedDict[tuple[str, str, tuple[float, float], float, int], bytes] = OrderedDict()
_SURFACE_CACHE: OrderedDict[tuple[str, int, str, str], BakedSurfaceMaps] = OrderedDict()
_NORMAL_CACHE: OrderedDict[tuple[str, float, int], bytes] = OrderedDict()


def generate_eye_texture_png(
    iris_hex: str = "#C78A2D",
    pupil: str = "round",
    *,
    uv_center: tuple[float, float] = (0.7725, 0.9445),
    uv_radius: float = 0.0125,
    size: int = 256,
) -> bytes:
    """Bake an sRGB eye texture with sclera, limbal ring, radial iris, and pupil.

    Defaults ``uv_center`` and ``uv_radius`` to the ``makehuman_hm08``
    ``helper-l-eye`` / ``helper-r-eye`` UV island ``[0.760..0.785, 0.932..0.957]``
    while filling the broader canvas with warm off-white sclera ``#F1ECE4``
    (MATERIALS.md §3.6: never pure ``#FFFFFF``).
    """
    cache_key = (iris_hex.upper(), pupil, uv_center, float(uv_radius), int(size))
    cached = _lru_get(_EYE_CACHE, cache_key)
    if cached is not None:
        return cached

    sclera = np.array(srgb_hex_to_rgb01("#F1ECE4"), dtype=np.float32)
    iris_rgb = np.array(srgb_hex_to_rgb01(iris_hex), dtype=np.float32)
    h, l, s = colorsys.rgb_to_hls(float(iris_rgb[0]), float(iris_rgb[1]), float(iris_rgb[2]))
    limbal_rgb = np.array(
        colorsys.hls_to_rgb(h, max(0.05, l * 0.32), min(1.0, s * 0.9)), dtype=np.float32
    )
    inner_rgb = np.array(
        colorsys.hls_to_rgb(h, min(0.92, l * 1.25), min(1.0, s * 1.1)), dtype=np.float32
    )

    u = np.linspace(0.0, 1.0, size, dtype=np.float32)[None, :]
    v = np.linspace(0.0, 1.0, size, dtype=np.float32)[:, None]
    du = (u - uv_center[0]) / max(uv_radius, 1e-4)
    dv = (v - uv_center[1]) / max(uv_radius, 1e-4)
    r = np.sqrt(du * du + dv * dv)
    theta = np.arctan2(dv, du)

    canvas = np.broadcast_to(sclera, (size, size, 3)).copy()
    iris_r = 0.52
    iris_mask = 1.0 - _smoothstep(iris_r - 0.05, iris_r + 0.03, r)
    fibres = 0.5 + 0.5 * np.sin(theta * 32.0 + 2.5 * np.sin(r * 12.0))
    radial_t = np.clip(r / iris_r, 0.0, 1.0)
    iris_col = (
        inner_rgb[None, None, :] * (1.0 - radial_t[..., None])
        + iris_rgb[None, None, :] * radial_t[..., None]
    )
    iris_col = iris_col * (0.85 + 0.25 * fibres[..., None])
    limbal = _smoothstep(iris_r - 0.14, iris_r - 0.02, r) * iris_mask
    iris_col = iris_col * (1.0 - 0.75 * limbal[..., None]) + limbal_rgb[None, None, :] * (
        0.75 * limbal[..., None]
    )
    canvas = canvas * (1.0 - iris_mask[..., None]) + iris_col * iris_mask[..., None]

    if pupil == "vertical_slit":
        pr = np.sqrt((du / 0.09) ** 2 + (dv / 0.34) ** 2)
    elif pupil == "horizontal":
        pr = np.sqrt((du / 0.34) ** 2 + (dv / 0.11) ** 2)
    else:
        pr = r / 0.21
    pupil_mask = (1.0 - _smoothstep(0.85, 1.08, pr)) * iris_mask
    pupil_rgb = np.array([0.02, 0.02, 0.025], dtype=np.float32)
    canvas = canvas * (1.0 - pupil_mask[..., None]) + pupil_rgb[None, None, :] * pupil_mask[..., None]

    png_out = _encode_png(np.round(np.clip(canvas, 0.0, 1.0) * 255.0).astype(np.uint8), "RGB")
    _lru_set(_EYE_CACHE, cache_key, png_out, _EYE_CACHE_MAX)
    return png_out


# ---------------------------------------------------------------------------
# Full L0-L3 character PBR baker
# ---------------------------------------------------------------------------


@dataclass
class BakedSurfaceMaps:
    """Composited PBR PNG textures and summary metadata for a character's skin/coat."""

    material_id: str
    size: int
    base_color_png: bytes
    metallic_roughness_png: bytes
    normal_png: bytes
    layer_ids: list[str]
    base_color_srgb_hex: str


def bake_character_surface_maps(
    base: BasePackage,
    character_materials: dict[str, Any],
    character_fur: dict[str, Any],
    materials_registry: MaterialRegistry,
    fur_library: FurLibrary | None = None,
    *,
    size: int | None = None,
) -> BakedSurfaceMaps:
    """Composite L0 ground + fur undertones + L1-L3 marking/decal/wear stack into PNG maps."""
    skin_cfg = (character_materials or {}).get("skin") or {}
    colors_cfg = (character_materials or {}).get("colors") or {}
    layers_cfg = (character_materials or {}).get("layers") or []

    # Default material choice: skin_furred_base if character carries a fur profile,
    # otherwise skin_smooth.
    default_mat_id = "skin_furred_base" if (character_fur or {}).get("profile") else "skin_smooth"
    mat_id = str(skin_cfg.get("material") or default_mat_id)
    skin_rec = materials_registry.get(mat_id)

    base_hex = (
        skin_cfg.get("base")
        or colors_cfg.get("primary")
        or skin_rec.default_base_color_hex()
    )
    if not is_hex_color(base_hex):
        base_hex = skin_rec.default_base_color_hex()

    tex_size = int(size or (DEFAULT_TEXTURE_SIZE if (layers_cfg or character_fur) else 256))

    surf_key = (
        base.id,
        tex_size,
        json.dumps(character_materials or {}, sort_keys=True, separators=(",", ":")),
        json.dumps(character_fur or {}, sort_keys=True, separators=(",", ":")),
    )
    cached_surf = _lru_get(_SURFACE_CACHE, surf_key)
    if cached_surf is not None:
        return cached_surf

    atlas = get_uv_atlas(base, size=tex_size)

    ground_rgb = np.array(srgb_hex_to_rgb01(base_hex), dtype=np.float32)
    color_map = np.broadcast_to(ground_rgb, (tex_size, tex_size, 3)).copy()

    base_rough = float(skin_cfg.get("roughness", skin_rec.default_roughness()))
    rough_map = np.full((tex_size, tex_size), base_rough, dtype=np.float32)

    # Optional subtle coat-profile regional undertone when fur profile is active
    # AND coat colours are NOT marked unsettled (wolves' "do not invent" rule).
    palette_name = str(skin_cfg.get("palette") or "")
    fur_prof = None
    if fur_library is not None and (character_fur or {}).get("profile"):
        fur_prof = fur_library.profile_for(character_fur)
    if fur_prof is not None and palette_name != "unsettled" and "base" in skin_cfg:
        undertone_scale = np.float32(0.18)
        for reg_name, reg_params in fur_prof.get("regions", {}).items():
            tip_hex = (reg_params.get("colour") or {}).get("tip")
            if is_hex_color(tip_hex) and reg_name in atlas.region_names:
                tip_rgb = np.array(srgb_hex_to_rgb01(tip_hex), dtype=np.float32)
                rmask = atlas.region_mask_2d([reg_name])
                bbox = atlas._mask_bbox(rmask)
                if bbox is not None:
                    y0, y1, x0, x1 = bbox
                    cm = color_map[y0:y1, x0:x1]
                    w = (rmask[y0:y1, x0:x1] * undertone_scale)[..., None]
                    cm += (tip_rgb - cm) * w

    scar_mask_accum = np.zeros((tex_size, tex_size), dtype=np.float32)
    scar_angle = 0.0
    applied_layer_ids: list[str] = []

    for lyr in layers_cfg:
        lid = str(lyr.get("id", "layer"))
        kind = str(lyr.get("kind", ""))
        opacity = float(lyr.get("opacity", 1.0))
        regions = lyr.get("regions")

        layer_mask: np.ndarray
        layer_bbox: tuple[int, int, int, int] | None = None
        rot_rad = 0.0
        if kind == "generator":
            reg_mask = atlas.region_mask_2d(regions)
            layer_bbox = atlas._mask_bbox(reg_mask)
            gen = lyr.get("generator") or {}
            gkind = str(gen.get("kind", ""))
            gparams = gen.get("params") or {}
            if gkind == "stripes":
                raw_mask = gen_stripes(gparams, size=tex_size)
            elif gkind == "rosettes":
                raw_mask = gen_spots(gparams, size=tex_size, rosettes=True)
            elif gkind == "spots":
                raw_mask = gen_spots(gparams, size=tex_size, rosettes=False)
            elif gkind == "countershade":
                raw_mask = gen_countershade(gparams, atlas)
            elif gkind == "saddle":
                raw_mask = gen_saddle(gparams, atlas)
            else:
                raw_mask = np.zeros((tex_size, tex_size), dtype=np.float32)
            layer_mask = raw_mask * reg_mask
            hex_col = lyr.get("colour") or gparams.get("colour")
        elif kind == "preset":
            reg_mask = atlas.region_mask_2d(regions)
            layer_bbox = atlas._mask_bbox(reg_mask)
            preset_id = str(lyr.get("preset", ""))
            layer_mask = eval_preset_marking(preset_id, atlas, reg_mask)
            hex_col = lyr.get("colour")
        elif kind == "decal":
            dec = lyr.get("decal") or {}
            anc = dec.get("anchor_region")
            dec_reg_mask = atlas.region_mask_2d([anc] if anc and not regions else regions)
            layer_bbox = atlas._mask_bbox(dec_reg_mask)
            stamp, rot_rad = eval_decal_stamp(
                dec,
                size=tex_size,
                mirror=bool(lyr.get("mirror", False)),
                mirror_convention=base.mirror_convention,
            )
            layer_mask = stamp * dec_reg_mask
            hex_col = lyr.get("colour") or dec.get("colour")
        else:
            layer_mask = np.zeros((tex_size, tex_size), dtype=np.float32)
            hex_col = lyr.get("colour")

        if layer_bbox is not None:
            y0, y1, x0, x1 = layer_bbox
            alpha_sub = np.clip(layer_mask[y0:y1, x0:x1] * np.float32(opacity), 0.0, 1.0)
            cm_sub = color_map[y0:y1, x0:x1]
            rm_sub = rough_map[y0:y1, x0:x1]
            lyr_mat_id = lyr.get("material")
            if lyr_mat_id == "scar_tissue":
                scar_rec = materials_registry.get("scar_tissue")
                if is_hex_color(hex_col):
                    target_rgb = np.array(srgb_hex_to_rgb01(hex_col), dtype=np.float32)
                else:
                    target_rgb = derive_scar_rgb(cm_sub)
                cm_sub += (target_rgb - cm_sub) * alpha_sub[..., None]
                rm_sub += (np.float32(scar_rec.default_roughness()) - rm_sub) * alpha_sub
                scar_mask_accum[y0:y1, x0:x1] = np.maximum(
                    scar_mask_accum[y0:y1, x0:x1], alpha_sub
                )
                scar_angle = rot_rad
            elif is_hex_color(hex_col):
                mark_rgb = np.array(srgb_hex_to_rgb01(hex_col), dtype=np.float32)
                cm_sub += (mark_rgb - cm_sub) * alpha_sub[..., None]

            if lyr_mat_id and lyr_mat_id != "scar_tissue" and lyr_mat_id in materials_registry:
                override_rec = materials_registry.get(lyr_mat_id)
                rm_sub += (np.float32(override_rec.default_roughness()) - rm_sub) * alpha_sub

        applied_layer_ids.append(lid)

    # Apply 4-px seam gutter bleed so UV island edges have zero mip/bilinear halo
    atlas.bleed_gutter(color_map)
    atlas.bleed_gutter(rough_map)

    base_u8 = np.round(np.clip(color_map, 0.0, 1.0) * 255.0).astype(np.uint8)
    # glTF metallicRoughnessTexture channel packing:
    # R = ambient occlusion (255 = 1.0), G = perceptual roughness, B = metallic (0 = dielectric)
    mr_u8 = np.zeros((tex_size, tex_size, 3), dtype=np.uint8)
    mr_u8[..., 0] = 255
    mr_u8[..., 1] = np.round(np.clip(rough_map, 0.0, 1.0) * 255.0).astype(np.uint8)
    mr_u8[..., 2] = 0

    has_scars = bool(np.any(scar_mask_accum > 1e-3))
    if not has_scars:
        normal_key = (skin_rec.id, float(skin_rec.normal_strength()), tex_size)
        normal_png = _lru_get(_NORMAL_CACHE, normal_key)
        if normal_png is None:
            nrm_u8 = _procedural_normal_rgb(skin_rec, tex_size, scar_mask_accum, scar_angle)
            normal_png = _encode_png(nrm_u8, "RGB")
            _lru_set(_NORMAL_CACHE, normal_key, normal_png, _NORMAL_CACHE_MAX)
    else:
        nrm_u8 = _procedural_normal_rgb(skin_rec, tex_size, scar_mask_accum, scar_angle)
        normal_png = _encode_png(nrm_u8, "RGB")

    result = BakedSurfaceMaps(
        material_id=skin_rec.id,
        size=tex_size,
        base_color_png=_encode_png(base_u8, "RGB"),
        metallic_roughness_png=_encode_png(mr_u8, "RGB"),
        normal_png=normal_png,
        layer_ids=applied_layer_ids,
        base_color_srgb_hex=base_hex,
    )
    _lru_set(_SURFACE_CACHE, surf_key, result, _SURFACE_CACHE_MAX)
    return result
