"""Deterministic, morph-safe UV-space procedural surface patterning engine.

Implements pure Python + NumPy (stdlib-friendly, no Blender required, Pillow
optional) UV-space procedural texture, height/mask, and OpenGL (+Y)
tangent-space normal map generators covering:

- **Scales**: ``scales_hex``, ``scales_diamond``, ``ventral_scutes``
- **Feathers**: ``feathers_layered``
- **Coat / Skin Markings**: ``stripes``, ``rosettes``, ``spots``, ``piebald``,
  ``countershade``, ``saddle``

Parameter records follow ``anthroforge-v2/MARKINGS.md`` §3 so layers serialize
cleanly into ``.afchar.json`` character records and re-resolve deterministically
on any morph state or base UV layout.
"""

from __future__ import annotations

import math
import struct
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .materials import MARKING_REGIONS

try:
    from PIL import Image as _PILImage
except ImportError:  # pragma: no cover - tested via optional-PIL fallback
    _PILImage = None

# ---------------------------------------------------------------------------
# Pattern taxonomy & MARKINGS.md constants
# ---------------------------------------------------------------------------

SCALE_KINDS: tuple[str, ...] = ("scales_hex", "scales_diamond", "ventral_scutes")
FEATHER_KINDS: tuple[str, ...] = ("feathers_layered",)
MARKING_KINDS: tuple[str, ...] = (
    "stripes",
    "rosettes",
    "spots",
    "piebald",
    "countershade",
    "saddle",
)
PATTERN_KINDS: tuple[str, ...] = SCALE_KINDS + FEATHER_KINDS + MARKING_KINDS
NORMAL_CAPABLE_KINDS: frozenset[str] = frozenset(SCALE_KINDS + FEATHER_KINDS)

STACK_NAMES: tuple[str, ...] = ("markings", "decals", "wear")
STACK_ORDER: dict[str, int] = {name: idx for idx, name in enumerate(STACK_NAMES)}

GENERATOR_VERSION = "1.0.0"


# ---------------------------------------------------------------------------
# Data records
# ---------------------------------------------------------------------------


@dataclass
class SurfacePatternLayer:
    """JSON-serializable layer record matching ``anthroforge-v2/MARKINGS.md`` §3."""

    id: str
    generator_kind: str
    seed: int = 1
    params: dict[str, Any] = field(default_factory=dict)
    stack: str = "markings"
    regions: list[str] = field(default_factory=list)
    opacity: float = 1.0
    mirror: bool = False
    provenance: dict[str, Any] = field(
        default_factory=lambda: {
            "engine": "anthroforge.surface_patterns",
            "version": GENERATOR_VERSION,
        }
    )

    def __post_init__(self) -> None:
        if not self.id or not isinstance(self.id, str):
            raise ValueError("layer 'id' must be a non-empty string")
        if self.generator_kind not in PATTERN_KINDS:
            raise ValueError(
                f"unknown generator kind {self.generator_kind!r}; "
                f"expected one of {PATTERN_KINDS}"
            )
        if self.stack not in STACK_ORDER:
            raise ValueError(
                f"unknown stack {self.stack!r}; expected one of {STACK_NAMES}"
            )
        if isinstance(self.seed, bool) or not isinstance(self.seed, int):
            raise ValueError(f"seed must be an int, got {self.seed!r}")
        if not (0.0 <= float(self.opacity) <= 1.0):
            raise ValueError(f"opacity must be in [0, 1], got {self.opacity!r}")
        self.opacity = float(self.opacity)
        self.mirror = bool(self.mirror)
        self.params = dict(self.params)
        self.regions = list(self.regions)

    def to_dict(self) -> dict[str, Any]:
        """Serialize to the ``MARKINGS.md`` §3 layer dictionary schema."""
        return {
            "id": self.id,
            "stack": self.stack,
            "kind": "generator",
            "generator": {
                "kind": self.generator_kind,
                "seed": self.seed,
                "params": dict(self.params),
            },
            "regions": list(self.regions),
            "opacity": self.opacity,
            "mirror": self.mirror,
            "provenance": dict(self.provenance),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SurfacePatternLayer:
        """Deserialize from a ``MARKINGS.md`` §3 layer dictionary."""
        if not isinstance(data, Mapping):
            raise ValueError("layer record must be a mapping")
        kind = data.get("kind", "generator")
        if kind != "generator":
            raise ValueError(f"expected layer kind 'generator', got {kind!r}")
        gen = data.get("generator")
        if not isinstance(gen, Mapping):
            raise ValueError("layer record missing 'generator' object")
        return cls(
            id=str(data["id"]),
            generator_kind=str(gen["kind"]),
            seed=int(gen.get("seed", 1)),
            params=dict(gen.get("params", {})),
            stack=str(data.get("stack", "markings")),
            regions=list(data.get("regions", [])),
            opacity=float(data.get("opacity", 1.0)),
            mirror=bool(data.get("mirror", False)),
            provenance=dict(
                data.get(
                    "provenance",
                    {
                        "engine": "anthroforge.surface_patterns",
                        "version": GENERATOR_VERSION,
                    },
                )
            ),
        )


@dataclass
class SurfacePatternResult:
    """Output of :func:`generate_pattern` in base UV space."""

    kind: str
    seed: int
    size: tuple[int, int]  # (width, height)
    params: dict[str, Any]
    mirror: bool
    mask: np.ndarray  # float32 (H, W) in [0, 1]
    height: np.ndarray | None = None  # float32 (H, W) in [0, 1]
    normal: np.ndarray | None = None  # float32 (H, W, 3) OpenGL +Y unit normals

    def mask_u8(self) -> np.ndarray:
        """Grayscale mask encoded as uint8 ``(H, W)`` in ``[0, 255]``."""
        return _float01_to_u8(self.mask)

    def height_u8(self) -> np.ndarray | None:
        """Height map encoded as uint8 ``(H, W)`` in ``[0, 255]``, if present."""
        if self.height is None:
            return None
        return _float01_to_u8(self.height)

    def normal_u8(self) -> np.ndarray | None:
        """OpenGL (+Y) tangent-space normal encoded as uint8 ``(H, W, 3)``."""
        if self.normal is None:
            return None
        return encode_normal_u8(self.normal)

    def to_pil_mask(self):
        """Return mask as a ``PIL.Image.Image`` (mode ``'L'``)."""
        if _PILImage is None:
            raise RuntimeError("Pillow is not installed")
        return _PILImage.fromarray(self.mask_u8(), mode="L")

    def to_pil_height(self):
        """Return height map as a ``PIL.Image.Image`` (mode ``'L'``), or None."""
        if self.height is None:
            return None
        if _PILImage is None:
            raise RuntimeError("Pillow is not installed")
        return _PILImage.fromarray(self.height_u8(), mode="L")

    def to_pil_normal(self):
        """Return OpenGL normal map as a ``PIL.Image.Image`` (mode ``'RGB'``), or None."""
        if self.normal is None:
            return None
        if _PILImage is None:
            raise RuntimeError("Pillow is not installed")
        return _PILImage.fromarray(self.normal_u8(), mode="RGB")

    def save_pngs(self, out_dir: str | Path, prefix: str | None = None) -> dict[str, Path]:
        """Write mask (and height / normal when present) as PNGs.

        Works with Pillow when installed, or via a pure-stdlib PNG writer
        fallback otherwise.
        """
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        stem = prefix or self.kind
        written: dict[str, Path] = {}

        mask_path = out / f"{stem}_mask.png"
        write_png(mask_path, self.mask_u8())
        written["mask"] = mask_path

        if self.height is not None:
            height_path = out / f"{stem}_height.png"
            write_png(height_path, self.height_u8())
            written["height"] = height_path

        if self.normal is not None:
            normal_path = out / f"{stem}_nor_gl.png"
            write_png(normal_path, self.normal_u8())
            written["normal"] = normal_path

        return written


# ---------------------------------------------------------------------------
# Color, image, and math helpers
# ---------------------------------------------------------------------------


def _parse_size(size: int | tuple[int, int]) -> tuple[int, int]:
    """Normalize size to ``(width, height)`` and validate dimensions."""
    if isinstance(size, int) and not isinstance(size, bool):
        w = h = size
    elif isinstance(size, (tuple, list)) and len(size) == 2:
        w, h = int(size[0]), int(size[1])
    else:
        raise ValueError(f"size must be an int or (width, height) pair, got {size!r}")
    if w < 2 or h < 2:
        raise ValueError(f"size dimensions must be >= 2, got {(w, h)!r}")
    return w, h


def _float01_to_u8(arr: np.ndarray) -> np.ndarray:
    return np.clip(np.rint(np.asarray(arr, dtype=np.float32) * 255.0), 0.0, 255.0).astype(
        np.uint8
    )


def parse_color(color: str | Sequence[int | float]) -> tuple[int, int, int]:
    """Parse an sRGB hex string (``#RRGGBB`` / ``#RGB``) or RGB tuple."""
    if isinstance(color, str):
        s = color.strip().lstrip("#")
        if len(s) == 3:
            s = "".join(ch * 2 for ch in s)
        if len(s) != 6:
            raise ValueError(f"invalid hex color: {color!r}")
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    if isinstance(color, Sequence) and len(color) == 3:
        vals = [float(c) for c in color]
        if all(0.0 <= v <= 1.0 for v in vals) and any(isinstance(c, float) for c in color):
            return tuple(int(round(v * 255.0)) for v in vals)  # type: ignore[return-value]
        return tuple(int(max(0, min(255, round(v)))) for v in vals)  # type: ignore[return-value]
    raise ValueError(f"unsupported color specification: {color!r}")


def write_png(path: str | Path, array: np.ndarray) -> Path:
    """Write a ``uint8`` grayscale ``(H, W)`` or RGB ``(H, W, 3)`` array to PNG."""
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    arr = np.ascontiguousarray(array, dtype=np.uint8)
    if _PILImage is not None:
        mode = "L" if arr.ndim == 2 else "RGB"
        _PILImage.fromarray(arr, mode=mode).save(dest)
        return dest

    # Pure-stdlib PNG writer fallback (works when Pillow is not installed).
    if arr.ndim == 2:
        h, w = arr.shape
        color_type = 0
        raw = b"".join(b"\x00" + arr[r].tobytes() for r in range(h))
    elif arr.ndim == 3 and arr.shape[2] == 3:
        h, w, _ = arr.shape
        color_type = 2
        raw = b"".join(b"\x00" + arr[r].tobytes() for r in range(h))
    else:
        raise ValueError(f"expected (H, W) or (H, W, 3) uint8 array, got {arr.shape}")

    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, color_type, 0, 0, 0)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw, level=6))
        + _chunk(b"IEND", b"")
    )
    dest.write_bytes(png_bytes)
    return dest


def _smoothstep(edge0: float | np.ndarray, edge1: float | np.ndarray, x: np.ndarray) -> np.ndarray:
    x32 = np.asarray(x, dtype=np.float32)
    e0 = np.asarray(edge0, dtype=np.float32) if isinstance(edge0, np.ndarray) else np.float32(edge0)
    e1 = np.asarray(edge1, dtype=np.float32) if isinstance(edge1, np.ndarray) else np.float32(edge1)
    if isinstance(e0, np.ndarray) or isinstance(e1, np.ndarray):
        diff = e1 - e0
        denom = np.where(diff != np.float32(0.0), diff, np.float32(1.0))
    else:
        diff = np.float32(e1 - e0)
        denom = diff if diff != np.float32(0.0) else np.float32(1.0)
    t = np.clip((x32 - e0) / denom, np.float32(0.0), np.float32(1.0))
    return t * t * (np.float32(3.0) - np.float32(2.0) * t)


def _gaussian_blur_2d(arr: np.ndarray, sigma: float, *, wrap: bool = False) -> np.ndarray:
    """Separable 2D Gaussian blur in pure NumPy."""
    if sigma <= 1e-4:
        return arr.astype(np.float32, copy=False)
    radius = max(1, int(math.ceil(sigma * 3.0)))
    xs = np.arange(-radius, radius + 1, dtype=np.float32)
    kernel = np.exp(-0.5 * (xs / float(sigma)) ** 2)
    kernel /= kernel.sum()

    mode = "wrap" if wrap else "edge"
    h, w = arr.shape

    # Horizontal pass
    padded_x = np.pad(arr.astype(np.float32, copy=False), ((0, 0), (radius, radius)), mode=mode)
    tmp = np.zeros((h, w), dtype=np.float32)
    for k, kv in enumerate(kernel):
        tmp += kv * padded_x[:, k : k + w]

    # Vertical pass
    padded_y = np.pad(tmp, ((radius, radius), (0, 0)), mode=mode)
    out = np.zeros((h, w), dtype=np.float32)
    for k, kv in enumerate(kernel):
        out += kv * padded_y[k : k + h, :]
    return out


def _value_noise_2d(
    h: int,
    w: int,
    freq_y: int,
    freq_x: int,
    rng: np.random.Generator,
    *,
    wrap: bool = True,
) -> np.ndarray:
    """Smooth quintic-interpolated 2D value noise in ``[0, 1]``."""
    fy = max(1, int(freq_y))
    fx = max(1, int(freq_x))
    grid = rng.random((fy, fx), dtype=np.float32)

    v = np.linspace(0.0, fy, h, endpoint=False, dtype=np.float32)
    u = np.linspace(0.0, fx, w, endpoint=False, dtype=np.float32)

    iy0 = np.floor(v).astype(np.int32)
    ix0 = np.floor(u).astype(np.int32)
    ty = v - iy0
    tx = u - ix0

    # Quintic fade
    sy = ty * ty * ty * (ty * (ty * 6.0 - 15.0) + 10.0)
    sx = tx * tx * tx * (tx * (tx * 6.0 - 15.0) + 10.0)

    if wrap:
        iy1 = (iy0 + 1) % fy
        ix1 = (ix0 + 1) % fx
    else:
        iy1 = np.minimum(iy0 + 1, fy - 1)
        ix1 = np.minimum(ix0 + 1, fx - 1)

    c00 = grid[iy0[:, None], ix0[None, :]]
    c10 = grid[iy0[:, None], ix1[None, :]]
    c01 = grid[iy1[:, None], ix0[None, :]]
    c11 = grid[iy1[:, None], ix1[None, :]]

    top = c00 + (c10 - c00) * sx[None, :]
    bot = c01 + (c11 - c01) * sx[None, :]
    return (top + (bot - top) * sy[:, None]).astype(np.float32)


def _fbm_2d(
    h: int,
    w: int,
    base_freq: float,
    rng: np.random.Generator,
    *,
    octaves: int = 4,
    persistence: float = 0.5,
    wrap: bool = True,
) -> np.ndarray:
    """Multi-octave fractal Brownian motion in ``[0, 1]``."""
    acc = np.zeros((h, w), dtype=np.float32)
    amp = 1.0
    norm = 0.0
    freq = max(1.0, float(base_freq))
    for _ in range(max(1, int(octaves))):
        fy = max(1, int(round(freq)))
        fx = max(1, int(round(freq * (w / max(h, 1)))))
        acc += amp * _value_noise_2d(h, w, fy, fx, rng, wrap=wrap)
        norm += amp
        amp *= persistence
        freq *= 2.0
    return (acc / max(norm, 1e-6)).astype(np.float32)


# ---------------------------------------------------------------------------
# OpenGL (+Y) tangent-space normal maps & mirror symmetry
# ---------------------------------------------------------------------------


def height_to_normal_gl(
    height: np.ndarray,
    *,
    strength: float = 1.0,
    wrap: bool = True,
) -> np.ndarray:
    """Convert a ``[0, 1]`` height field into an OpenGL (+Y) unit normal map.

    Convention (glTF / Blender ``*_nor_gl``):
    - ``+X`` points right (increasing image column / UV ``u``).
    - ``+Y`` points up (decreasing image row / increasing UV ``v``).
    - ``+Z`` points out of the surface (strictly positive everywhere).
    """
    h = np.asarray(height, dtype=np.float32)
    if h.ndim != 2:
        raise ValueError(f"height must be 2D, got shape {h.shape}")
    s = float(strength)

    if wrap:
        h_l = np.roll(h, 1, axis=1)
        h_r = np.roll(h, -1, axis=1)
        h_u = np.roll(h, 1, axis=0)
        h_d = np.roll(h, -1, axis=0)
    else:
        padded = np.pad(h, ((1, 1), (1, 1)), mode="edge")
        h_l = padded[1:-1, :-2]
        h_r = padded[1:-1, 2:]
        h_u = padded[:-2, 1:-1]
        h_d = padded[2:, 1:-1]

    dh_dx = (h_r - h_l) * 0.5
    dh_dr = (h_d - h_u) * 0.5  # row increases downward (-Y in OpenGL UV space)

    nx = -s * dh_dx
    ny = s * dh_dr  # = -s * dh/dY_gl
    nz = np.ones_like(h, dtype=np.float32)

    inv_len = 1.0 / np.sqrt(nx * nx + ny * ny + nz * nz)
    normal = np.stack((nx * inv_len, ny * inv_len, nz * inv_len), axis=-1)
    return normal.astype(np.float32)


def encode_normal_u8(normal: np.ndarray) -> np.ndarray:
    """Encode unit tangent-space normals ``[-1, 1]`` to ``uint8`` ``[0, 255]``."""
    return np.clip(np.rint((np.asarray(normal, dtype=np.float32) * 0.5 + 0.5) * 255.0), 0.0, 255.0).astype(
        np.uint8
    )


def blend_normals_whiteout(
    base_normal: np.ndarray,
    detail_normal: np.ndarray,
    weight: float = 1.0,
) -> np.ndarray:
    """Blend two OpenGL tangent-space normal maps using Whiteout blending."""
    n1 = np.asarray(base_normal, dtype=np.float32)
    n2 = np.asarray(detail_normal, dtype=np.float32)
    w = float(np.clip(weight, 0.0, 1.0))
    nx = n1[..., 0] + n2[..., 0] * w
    ny = n1[..., 1] + n2[..., 1] * w
    nz = n1[..., 2] * (1.0 - w + w * n2[..., 2])
    nz = np.maximum(nz, 1e-4)
    inv_len = 1.0 / np.sqrt(nx * nx + ny * ny + nz * nz)
    return np.stack((nx * inv_len, ny * inv_len, nz * inv_len), axis=-1).astype(np.float32)


def _mirror_scalar_uv(arr: np.ndarray) -> np.ndarray:
    """Enforce exact sagittal mirror symmetry across ``u = 0.5``."""
    out = arr.astype(np.float32, copy=True)
    w = out.shape[1]
    half = w // 2
    out[:, w - half :] = out[:, :half][:, ::-1]
    return out


def _mirror_normal_uv(normal: np.ndarray) -> np.ndarray:
    """Mirror an OpenGL tangent-space normal map across ``u = 0.5``.

    Negates the tangent X component on the mirrored half so lighting remains
    physically symmetric across the sagittal seam.
    """
    out = normal.astype(np.float32, copy=True)
    w = out.shape[1]
    half = w // 2
    mirrored = out[:, :half, :][:, ::-1, :].copy()
    mirrored[..., 0] = -mirrored[..., 0]
    out[:, w - half :, :] = mirrored
    if w % 2 == 1:
        mid = half
        out[:, mid, 0] = 0.0
        inv_len = 1.0 / np.sqrt(out[:, mid, 1] ** 2 + out[:, mid, 2] ** 2)
        out[:, mid, 1] *= inv_len
        out[:, mid, 2] *= inv_len
    return out


# ---------------------------------------------------------------------------
# Scale generators
# ---------------------------------------------------------------------------


def _gen_scales_hex(
    params: Mapping[str, Any],
    size: tuple[int, int],
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Overlapping hexagonal / draconic keratin scales."""
    w, h = size
    cols = max(2, int(params.get("cols", 14)))
    rows = max(2, int(params.get("rows", max(2, round(cols * 1.15 * (h / w))))))
    bevel = float(np.clip(params.get("bevel", 0.22), 0.04, 0.48))
    dome = float(np.clip(params.get("dome", 0.65), 0.0, 1.0))
    jitter = float(np.clip(params.get("jitter", 0.07), 0.0, 0.25))
    variation = float(np.clip(params.get("variation", 0.14), 0.0, 0.4))
    normal_strength = float(params.get("normal_strength", 6.0))

    # Per-cell deterministic jitter & height/ridge variation
    jx_tbl = rng.uniform(-jitter, jitter, size=(rows, cols)).astype(np.float32)
    jy_tbl = rng.uniform(-jitter, jitter, size=(rows, cols)).astype(np.float32)
    h_var_tbl = (1.0 + rng.uniform(-variation, variation, size=(rows, cols))).astype(np.float32)

    u = (np.arange(w, dtype=np.float32) + 0.5) / w
    v = (np.arange(h, dtype=np.float32) + 0.5) / h
    gx = u[None, :] * cols
    gy = v[:, None] * rows

    base_row = np.floor(gy).astype(np.int32)
    height = np.zeros((h, w), dtype=np.float32)

    # Shingle painter's order: dr = +1 (below) -> 0 -> -1 (above overlaps below)
    for dr in (1, 0, -1):
        rr = base_row + dr
        rr_mod = rr % rows
        row_shift = (rr_mod & 1).astype(np.float32) * 0.5
        base_col = np.floor(gx - row_shift).astype(np.int32)

        for dc in (-1, 0, 1):
            cc = base_col + dc
            cc_mod = cc % cols

            cx = cc.astype(np.float32) + 0.5 + row_shift + jx_tbl[rr_mod, cc_mod]
            cy = rr.astype(np.float32) + 0.5 + jy_tbl[rr_mod, cc_mod]

            lx = (gx - cx) / 0.54
            ly = (gy - cy) / 0.72

            # Rounded hexagonal / draconic shield SDF
            ax = np.abs(lx)
            ay = np.abs(ly)
            hex_d = np.maximum(ax * 0.8660254 + ay * 0.5, ay)
            # Slight anterior narrowing for natural scale overlap
            hex_d = hex_d + np.maximum(-ly, 0.0) * 0.08

            inside = hex_d < 1.0
            if not np.any(inside):
                continue

            iy, ix = np.nonzero(inside)
            d = hex_d[iy, ix]
            ly_a = ly[iy, ix]

            edge_profile = _smoothstep(1.0, 1.0 - bevel, d)
            # Domed crown + subtle ramp toward posterior lip (ly > 0)
            radial_dome = np.sqrt(np.clip(np.float32(1.0) - d * d, np.float32(0.0), np.float32(1.0)))
            shingle_ramp = np.float32(0.55) + np.float32(0.45) * np.clip(
                (ly_a + np.float32(0.85)) / np.float32(1.7), np.float32(0.0), np.float32(1.0)
            )
            tile_h = (
                edge_profile
                * (np.float32(0.28) + np.float32(0.42) * shingle_ramp + np.float32(0.30 * dome) * radial_dome)
                * h_var_tbl[rr_mod[iy, 0], cc_mod[iy, ix]]
            )
            # Painter's order: upper row cleanly overlaps lower row inside its rim
            blend = _smoothstep(1.0, 0.88, d)
            height[iy, ix] = height[iy, ix] * (np.float32(1.0) - blend) + tile_h * blend

    # Subtle keratin micro-grain
    grain = _value_noise_2d(h, w, max(8, rows * 4), max(8, cols * 4), rng, wrap=True)
    height = np.clip(height * (0.94 + 0.06 * grain), 0.0, 1.0).astype(np.float32)
    mask = height.copy()
    normal = height_to_normal_gl(height, strength=normal_strength, wrap=True)
    return mask, height, normal


def _gen_scales_diamond(
    params: Mapping[str, Any],
    size: tuple[int, int],
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Overlapping reptilian / serpentine diamond scales with optional dorsal keel."""
    w, h = size
    cols = max(2, int(params.get("cols", 16)))
    rows = max(2, int(params.get("rows", max(2, round(cols * 1.25 * (h / w))))))
    keel = float(np.clip(params.get("keel", 0.35), 0.0, 0.8))
    bevel = float(np.clip(params.get("bevel", 0.20), 0.04, 0.45))
    jitter = float(np.clip(params.get("jitter", 0.06), 0.0, 0.2))
    variation = float(np.clip(params.get("variation", 0.14), 0.0, 0.4))
    normal_strength = float(params.get("normal_strength", 6.5))

    jx_tbl = rng.uniform(-jitter, jitter, size=(rows, cols)).astype(np.float32)
    jy_tbl = rng.uniform(-jitter, jitter, size=(rows, cols)).astype(np.float32)
    h_var_tbl = (1.0 + rng.uniform(-variation, variation, size=(rows, cols))).astype(np.float32)

    u = (np.arange(w, dtype=np.float32) + 0.5) / w
    v = (np.arange(h, dtype=np.float32) + 0.5) / h
    gx = u[None, :] * cols
    gy = v[:, None] * rows

    base_row = np.floor(gy).astype(np.int32)
    height = np.zeros((h, w), dtype=np.float32)

    for dr in (1, 0, -1):
        rr = base_row + dr
        rr_mod = rr % rows
        row_shift = (rr_mod & 1).astype(np.float32) * 0.5
        base_col = np.floor(gx - row_shift).astype(np.int32)

        for dc in (-1, 0, 1):
            cc = base_col + dc
            cc_mod = cc % cols

            cx = cc.astype(np.float32) + 0.5 + row_shift + jx_tbl[rr_mod, cc_mod]
            cy = rr.astype(np.float32) + 0.5 + jy_tbl[rr_mod, cc_mod]

            lx = (gx - cx) / 0.56
            ly = (gy - cy) / 0.86

            # Smooth diamond (L1/L2 blend) SDF
            l1 = np.abs(lx) + np.abs(ly)
            l2 = np.sqrt(lx * lx + ly * ly)
            diamond_d = 0.78 * l1 + 0.22 * l2

            inside = diamond_d < 1.0
            if not np.any(inside):
                continue

            iy, ix = np.nonzero(inside)
            d = diamond_d[iy, ix]
            lx_a = lx[iy, ix]
            ly_a = ly[iy, ix]

            edge_profile = _smoothstep(1.0, 1.0 - bevel, d)
            dome_h = np.clip(np.float32(1.0) - d * d, np.float32(0.0), np.float32(1.0))
            keel_ridge = (
                np.float32(keel)
                * np.exp(-((lx_a / np.float32(0.16)) ** 2))
                * np.clip(np.float32(1.0) - np.abs(ly_a) * np.float32(0.9), np.float32(0.0), np.float32(1.0))
            )
            shingle_ramp = np.float32(0.55) + np.float32(0.45) * np.clip(
                (ly_a + np.float32(0.9)) / np.float32(1.8), np.float32(0.0), np.float32(1.0)
            )

            tile_h = (
                edge_profile
                * (np.float32(0.24) + np.float32(0.36) * shingle_ramp + np.float32(0.25) * dome_h + keel_ridge)
                * h_var_tbl[rr_mod[iy, 0], cc_mod[iy, ix]]
            )
            blend = _smoothstep(1.0, 0.88, d)
            height[iy, ix] = height[iy, ix] * (np.float32(1.0) - blend) + tile_h * blend

    grain = _value_noise_2d(h, w, max(8, rows * 4), max(8, cols * 4), rng, wrap=True)
    height = np.clip(height * (0.95 + 0.05 * grain), 0.0, 1.0).astype(np.float32)
    mask = height.copy()
    normal = height_to_normal_gl(height, strength=normal_strength, wrap=True)
    return mask, height, normal


def _gen_ventral_scutes(
    params: Mapping[str, Any],
    size: tuple[int, int],
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Broad horizontal overlapping ventral belly scute plates."""
    w, h = size
    bands = max(2, int(params.get("bands", 14)))
    arch = float(np.clip(params.get("arch", 0.08), -0.35, 0.35))
    lip_bevel = float(np.clip(params.get("lip_bevel", 0.16), 0.04, 0.4))
    striae = float(np.clip(params.get("striae", 0.07), 0.0, 0.25))
    jitter = float(np.clip(params.get("jitter", 0.04), 0.0, 0.15))
    variation = float(np.clip(params.get("variation", 0.10), 0.0, 0.35))
    normal_strength = float(params.get("normal_strength", 5.5))

    u = (np.arange(w, dtype=np.float32) + 0.5) / w
    v = (np.arange(h, dtype=np.float32) + 0.5) / h

    # Gentle anatomical belly arch across u
    arch_offset = arch * np.cos((u - 0.5) * math.pi)
    gy = (v[:, None] + arch_offset[None, :] / bands) * bands

    # Slight per-band height & organic seam wobble
    band_idx = np.floor(gy).astype(np.int32) % bands
    band_var = (1.0 + rng.uniform(-variation, variation, size=(bands,))).astype(np.float32)
    band_jitter = rng.uniform(-jitter, jitter, size=(bands,)).astype(np.float32)

    local_y = (gy - np.floor(gy) + band_jitter[band_idx]) % 1.0

    # Broad flat plate ramping gently to a bevelled posterior lip, then crisp seam
    anterior_tuck = _smoothstep(0.0, lip_bevel * 0.9, local_y)
    posterior_lip = _smoothstep(1.0, 1.0 - lip_bevel, local_y)
    plate_profile = anterior_tuck * posterior_lip
    shingle_slope = 0.70 + 0.30 * local_y

    # Subtle longitudinal micro-striae + organic surface variation
    striae_noise = _value_noise_2d(h, w, max(4, bands), max(24, w // 6), rng, wrap=True)
    broad_noise = _value_noise_2d(h, w, max(4, bands // 2), 6, rng, wrap=True)

    height = (
        plate_profile
        * shingle_slope
        * band_var[band_idx]
        * (1.0 - striae + striae * striae_noise)
        * (0.94 + 0.06 * broad_noise)
    )
    height = np.clip(height, 0.0, 1.0).astype(np.float32)
    mask = height.copy()
    normal = height_to_normal_gl(height, strength=normal_strength, wrap=True)
    return mask, height, normal


# ---------------------------------------------------------------------------
# Feather generator
# ---------------------------------------------------------------------------


def _gen_feathers_layered(
    params: Mapping[str, Any],
    size: tuple[int, int],
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Overlapping avian / gryphon contour feather tiles with barb micro-normals."""
    w, h = size
    cols = max(2, int(params.get("cols", 10)))
    rows = max(2, int(params.get("rows", max(2, round(cols * 1.1 * (h / w))))))
    barb_freq = float(np.clip(params.get("barb_freq", 26.0), 4.0, 80.0))
    barb_angle_deg = float(np.clip(params.get("barb_angle_deg", 32.0), 5.0, 75.0))
    barb_depth = float(np.clip(params.get("barb_depth", 0.18), 0.0, 0.45))
    rachis_width = float(np.clip(params.get("rachis_width", 0.065), 0.015, 0.2))
    rachis_height = float(np.clip(params.get("rachis_height", 0.22), 0.0, 0.5))
    jitter = float(np.clip(params.get("jitter", 0.07), 0.0, 0.22))
    variation = float(np.clip(params.get("variation", 0.14), 0.0, 0.4))
    normal_strength = float(params.get("normal_strength", 6.0))

    jx_tbl = rng.uniform(-jitter, jitter, size=(rows, cols)).astype(np.float32)
    jy_tbl = rng.uniform(-jitter, jitter, size=(rows, cols)).astype(np.float32)
    h_var_tbl = (1.0 + rng.uniform(-variation, variation, size=(rows, cols))).astype(np.float32)
    phase_tbl = rng.uniform(0.0, 2.0 * math.pi, size=(rows, cols)).astype(np.float32)

    u = (np.arange(w, dtype=np.float32) + 0.5) / w
    v = (np.arange(h, dtype=np.float32) + 0.5) / h
    gx = u[None, :] * cols
    gy = v[:, None] * rows

    base_row = np.floor(gy).astype(np.int32)
    height = np.zeros((h, w), dtype=np.float32)

    theta = math.radians(barb_angle_deg)
    cos_t = np.float32(math.cos(theta))
    sin_t = np.float32(math.sin(theta))
    notch_freq = np.float32(2.0 * math.pi * barb_freq * 0.35)
    barb_freq_rad = np.float32(2.0 * math.pi * barb_freq)

    # Shingle painter's order: upper feathers overlap lower feathers
    for dr in (1, 0, -1):
        rr = base_row + dr
        rr_mod = rr % rows
        row_shift = (rr_mod & 1).astype(np.float32) * 0.5
        base_col = np.floor(gx - row_shift).astype(np.int32)

        for dc in (-1, 0, 1):
            cc = base_col + dc
            cc_mod = cc % cols

            cx = cc.astype(np.float32) + 0.5 + row_shift + jx_tbl[rr_mod, cc_mod]
            cy = rr.astype(np.float32) + 0.5 + jy_tbl[rr_mod, cc_mod]

            lx = (gx - cx) / 0.56
            ly = (gy - cy) / 0.88  # elongated contour feather

            # Obovate contour feather silhouette: slightly tapered base, rounded tip
            width_taper = np.clip(1.0 - 0.22 * np.maximum(-ly, 0.0) - 0.12 * np.maximum(ly, 0.0) ** 2, 0.55, 1.15)
            feather_d = np.sqrt((lx / width_taper) ** 2 + ly * ly)

            # Since |notch| <= 0.025 and smoothstep <= 1.0, vane_d < 1.0 requires feather_d < 1.025
            cand = feather_d < np.float32(1.026)
            if not np.any(cand):
                continue

            cy_idx, cx_idx = np.nonzero(cand)
            fd_c = feather_d[cy_idx, cx_idx]
            lx_c = lx[cy_idx, cx_idx]
            ly_c = ly[cy_idx, cx_idx]
            rr_c = rr_mod[cy_idx, 0]
            cc_c = cc_mod[cy_idx, cx_idx]
            phase_c = phase_tbl[rr_c, cc_c]

            # Subtle natural barb-split micro-notches near the vane rim
            barb_coord_c = np.abs(lx_c) * cos_t + (ly_c + np.float32(1.0)) * sin_t
            notch_c = np.float32(0.025) * np.sin(notch_freq * barb_coord_c + phase_c)
            vane_d_c = fd_c + notch_c * _smoothstep(0.65, 1.0, fd_c)

            in_c = vane_d_c < np.float32(1.0)
            if not np.any(in_c):
                continue

            iy = cy_idx[in_c]
            ix = cx_idx[in_c]
            fd = fd_c[in_c]
            vd = vane_d_c[in_c]
            lx_a = lx_c[in_c]
            ly_a = ly_c[in_c]
            barb_coord_a = barb_coord_c[in_c]
            phase_a = phase_c[in_c]
            rr_a = rr_c[in_c]
            cc_a = cc_c[in_c]

            edge_alpha = _smoothstep(1.0, 0.84, vd)
            shingle_ramp = np.float32(0.45) + np.float32(0.55) * np.clip(
                (ly_a + np.float32(0.95)) / np.float32(1.9), np.float32(0.0), np.float32(1.0)
            )
            vane_dome = np.clip(np.float32(1.0) - np.float32(0.55) * fd * fd, np.float32(0.0), np.float32(1.0))

            # Central rachis shaft tapering from base (ly=-1) toward tip (ly=+1)
            rachis_taper = np.clip(
                np.float32(1.0) - np.float32(0.65) * (ly_a + np.float32(1.0)) * np.float32(0.5),
                np.float32(0.25),
                np.float32(1.0),
            )
            rw = np.float32(rachis_width) * rachis_taper
            rachis = (
                np.float32(rachis_height)
                * np.exp(-((lx_a / rw) ** 2))
                * np.clip(
                    np.float32(1.0) - np.maximum(ly_a - np.float32(0.55), np.float32(0.0)) * np.float32(2.2),
                    np.float32(0.0),
                    np.float32(1.0),
                )
            )

            # Angled V-chevron barb ridges fanning outward from rachis
            barb_wave = np.float32(0.5) + np.float32(0.5) * np.sin(
                barb_freq_rad * barb_coord_a + phase_a
            )
            barb_mask = _smoothstep(rw * np.float32(0.8), rw * np.float32(2.4), np.abs(lx_a)) * _smoothstep(
                1.0, 0.78, fd
            )
            barbs = np.float32(barb_depth) * barb_wave * barb_mask

            tile_h = (
                edge_alpha
                * (np.float32(0.22) + np.float32(0.36) * shingle_ramp + np.float32(0.22) * vane_dome + rachis + barbs)
                * h_var_tbl[rr_a, cc_a]
            )
            height[iy, ix] = height[iy, ix] * (np.float32(1.0) - edge_alpha) + tile_h * edge_alpha

    height = np.clip(height, 0.0, 1.0).astype(np.float32)
    mask = height.copy()
    normal = height_to_normal_gl(height, strength=normal_strength, wrap=True)
    return mask, height, normal


# ---------------------------------------------------------------------------
# Coat / skin marking generators
# ---------------------------------------------------------------------------


def _draw_tapered_band(
    canvas: np.ndarray,
    pts: list[tuple[float, float]],
    widths: list[float],
) -> None:
    """Anti-aliased vectorized tapered polyline rasterizer in pure NumPy."""
    h, w = canvas.shape
    for i in range(len(pts) - 1):
        x0, y0 = pts[i]
        x1, y1 = pts[i + 1]
        r0 = widths[i] * 0.5
        r1 = widths[i + 1] * 0.5
        rmax = max(r0, r1) + 1.5

        xmin = max(0, int(math.floor(min(x0, x1) - rmax)))
        xmax = min(w - 1, int(math.ceil(max(x0, x1) + rmax)))
        ymin = max(0, int(math.floor(min(y0, y1) - rmax)))
        ymax = min(h - 1, int(math.ceil(max(y0, y1) + rmax)))
        if xmin > xmax or ymin > ymax:
            continue

        xs = np.arange(xmin, xmax + 1, dtype=np.float32)[None, :]
        ys = np.arange(ymin, ymax + 1, dtype=np.float32)[:, None]

        dx = x1 - x0
        dy = y1 - y0
        seg_len2 = dx * dx + dy * dy
        if seg_len2 < 1e-6:
            t = np.zeros_like(xs + ys)
        else:
            t = np.clip(((xs - x0) * dx + (ys - y0) * dy) / seg_len2, 0.0, 1.0)
        px = x0 + t * dx
        py = y0 + t * dy
        dist = np.sqrt((xs - px) ** 2 + (ys - py) ** 2)
        rad = r0 + t * (r1 - r0)
        cov = np.clip(rad + 0.75 - dist, 0.0, 1.0)
        patch = canvas[ymin : ymax + 1, xmin : xmax + 1]
        np.maximum(patch, cov, out=patch)


def _gen_stripes(
    params: Mapping[str, Any],
    size: tuple[int, int],
    rng: np.random.Generator,
) -> np.ndarray:
    """Tiger / tabby branching tapered stripes or horizontal barring."""
    w, h = size
    # Support MARKINGS.md width_px (authored at 1024) scaled to target resolution
    scale_factor = min(w, h) / 1024.0
    orientation = str(params.get("orientation", "dorsal"))

    if orientation == "horizontal":
        # Barred plumage / limb barring (e.g. Thatch ventral barring)
        freq = float(params.get("freq", params.get("count", 18.0)))
        duty = float(params.get("duty", 0.4))
        warp_amp = float(params.get("warp_amp", 0.12))
        u = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
        v = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
        phase1 = float(rng.uniform(0.0, 2.0 * math.pi))
        phase2 = float(rng.uniform(0.0, 2.0 * math.pi))
        warp = warp_amp * (
            0.65 * np.sin(2.0 * math.pi * 3.0 * u + phase1)
            + 0.35 * np.sin(2.0 * math.pi * 7.0 * u + phase2)
        )
        wave = 0.5 + 0.5 * np.cos(2.0 * math.pi * freq * (v + warp / max(freq, 1.0)))
        thresh = 1.0 - float(np.clip(duty, 0.05, 0.95))
        mask = np.clip((wave - thresh) / max(1.0 - thresh, 1e-4), 0.0, 1.0).astype(np.float32)
        softness = float(np.clip(params.get("softness", 0.25), 0.0, 2.0))
        if softness > 0.0:
            sigma = softness * 3.0 * scale_factor
            mask = _gaussian_blur_2d(mask, sigma, wrap=False)
        return np.clip(mask, 0.0, 1.0).astype(np.float32)

    count = max(2, int(params.get("count", params.get("freq", 46))))
    width_px = float(params.get("width_px", 15.0)) * scale_factor
    width_px = max(1.5, width_px)
    branch_prob = float(np.clip(params.get("branch_prob", 0.4), 0.0, 1.0))
    softness = float(np.clip(params.get("softness", 0.35), 0.0, 2.0))

    canvas = np.zeros((h, w), dtype=np.float32)

    def spine_x(y: float) -> float:
        return w * 0.5 + w * 0.012 * math.sin(y / h * math.pi)

    def make_band(
        x0: float,
        y0: float,
        side: int,
        length: float,
        w0: float,
        droop: float,
    ) -> list[tuple[float, float]]:
        steps = 14
        pts: list[tuple[float, float]] = []
        widths: list[float] = []
        phase = float(rng.uniform(0.0, 2.0 * math.pi))
        for i in range(steps + 1):
            t = i / steps
            x = x0 + side * length * (t ** 0.92)
            y = y0 + droop * h * 0.10 * (t ** 1.6) + math.sin(t * 3.1 + phase) * h * 0.006
            pts.append((x, y))
            widths.append(max(1.0, w0 * ((1.0 - t) ** 0.72)))
        _draw_tapered_band(canvas, pts, widths)
        return pts

    ys = np.linspace(h * 0.04, h * 0.96, count)
    for y_val in ys:
        y0 = float(y_val + rng.normal(0.0, h * 0.008))
        for side in (-1, 1):
            if rng.random() < 0.08:
                continue
            length = float(w * rng.uniform(0.26, 0.40))
            w0 = float(width_px * rng.uniform(0.75, 1.30))
            pts = make_band(spine_x(y0), y0, side, length, w0, droop=float(rng.uniform(0.5, 1.0)))
            if rng.random() < branch_prob:
                bx, by = pts[len(pts) // 2]
                make_band(
                    bx,
                    by,
                    side,
                    length * float(rng.uniform(0.35, 0.55)),
                    w0 * 0.55,
                    droop=float(rng.uniform(1.4, 2.1)),
                )

    if softness > 0.0:
        sigma = softness * 4.0 * scale_factor
        canvas = _gaussian_blur_2d(canvas, sigma, wrap=False)
    return np.clip(canvas, 0.0, 1.0).astype(np.float32)


def _draw_ellipse_wrapped(
    canvas: np.ndarray,
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    rot_rad: float,
    value: float,
) -> None:
    """Stamp a rotated anti-aliased ellipse onto a seamlessly wrapping canvas."""
    h, w = canvas.shape
    rmax = max(rx, ry) + 1.5
    cos_r = math.cos(-rot_rad)
    sin_r = math.sin(-rot_rad)
    inv_rx = 1.0 / max(rx, 1e-4)
    inv_ry = 1.0 / max(ry, 1e-4)

    for ox in (-w, 0.0, w):
        ccx = cx + ox
        if ccx + rmax < 0 or ccx - rmax >= w:
            continue
        xmin = max(0, int(math.floor(ccx - rmax)))
        xmax = min(w - 1, int(math.ceil(ccx + rmax)))
        for oy in (-h, 0.0, h):
            ccy = cy + oy
            if ccy + rmax < 0 or ccy - rmax >= h:
                continue
            ymin = max(0, int(math.floor(ccy - rmax)))
            ymax = min(h - 1, int(math.ceil(ccy + rmax)))
            if xmin > xmax or ymin > ymax:
                continue

            dx = np.arange(xmin, xmax + 1, dtype=np.float32)[None, :] - ccx
            dy = np.arange(ymin, ymax + 1, dtype=np.float32)[:, None] - ccy
            lx = (dx * cos_r - dy * sin_r) * inv_rx
            ly = (dx * sin_r + dy * cos_r) * inv_ry
            d = np.sqrt(lx * lx + ly * ly)
            aa = np.clip((1.0 - d) * min(rx, ry) + 0.5, 0.0, 1.0) * value
            patch = canvas[ymin : ymax + 1, xmin : xmax + 1]
            np.maximum(patch, aa, out=patch)


def _gen_spots_or_rosettes(
    params: Mapping[str, Any],
    size: tuple[int, int],
    rng: np.random.Generator,
    *,
    rosettes: bool,
) -> np.ndarray:
    """Jittered-grid spots or leopard/jaguar broken-ring rosettes (seamless tile)."""
    w, h = size
    cols = max(2, int(params.get("cols", params.get("cells", 8 if rosettes else 9))))
    rows = max(2, int(params.get("rows", max(2, round(cols * (h / w))))))
    cell_x = w / cols
    cell_y = h / rows
    base_cell = min(cell_x, cell_y)

    if "radius_px" in params:
        radius = float(params["radius_px"]) * (min(w, h) / 1024.0)
    elif "radius" in params:
        radius = base_cell * float(params["radius"])
    else:
        radius = base_cell * (0.30 if rosettes else 0.24)
    radius = max(1.5, radius)

    density = float(np.clip(params.get("density", 0.92 if rosettes else 0.90), 0.05, 1.0))
    jitter_sigma = float(np.clip(params.get("jitter", 0.5), 0.0, 2.0)) * 0.32
    center_strength = float(np.clip(params.get("center_strength", 0.35), 0.0, 1.0))
    softness = float(np.clip(params.get("softness", 0.30 if rosettes else 0.25), 0.0, 2.0))

    canvas = np.zeros((h, w), dtype=np.float32)

    for gy in range(rows):
        for gx in range(cols):
            if rng.random() > density:
                continue
            cx = (gx + 0.5) * cell_x + float(rng.normal(0.0, cell_x * jitter_sigma))
            cy = (gy + 0.5) * cell_y + float(rng.normal(0.0, cell_y * jitter_sigma))
            r = radius * float(rng.uniform(0.80, 1.25))
            if not rosettes:
                _draw_ellipse_wrapped(
                    canvas,
                    cx,
                    cy,
                    r,
                    r * float(rng.uniform(0.80, 1.0)),
                    float(rng.uniform(0.0, math.pi)),
                    1.0,
                )
            else:
                _draw_ellipse_wrapped(canvas, cx, cy, r * 0.46, r * 0.46, 0.0, center_strength)
                n_blobs = int(rng.integers(5, 8))
                a0 = float(rng.uniform(0.0, 2.0 * math.pi))
                for j in range(n_blobs):
                    if rng.random() < 0.15:
                        continue
                    a = a0 + 2.0 * math.pi * j / n_blobs + float(rng.normal(0.0, 0.12))
                    bx = cx + 0.74 * r * math.cos(a)
                    by = cy + 0.74 * r * math.sin(a)
                    _draw_ellipse_wrapped(
                        canvas,
                        bx,
                        by,
                        r * 0.36,
                        r * 0.22,
                        a + math.pi * 0.5,
                        1.0,
                    )

    if softness > 0.0:
        sigma = softness * 3.0 * (min(w, h) / 1024.0)
        canvas = _gaussian_blur_2d(canvas, sigma, wrap=True)
    return np.clip(canvas, 0.0, 1.0).astype(np.float32)


def _gen_piebald(
    params: Mapping[str, Any],
    size: tuple[int, int],
    rng: np.random.Generator,
) -> np.ndarray:
    """Organic piebald coat blotches using multi-octave tileable fBm."""
    w, h = size
    coverage = float(np.clip(params.get("coverage", 0.42), 0.05, 0.95))
    scale = float(np.clip(params.get("scale", 4.0), 1.0, 24.0))
    octaves = max(1, min(6, int(params.get("octaves", 4))))
    softness = float(np.clip(params.get("softness", 0.10), 0.01, 0.45))

    field = _fbm_2d(h, w, base_freq=scale, rng=rng, octaves=octaves, persistence=0.52, wrap=True)
    # Pick threshold at the (1 - coverage) quantile so coverage is intuitive
    thresh = float(np.quantile(field, 1.0 - coverage))
    half_band = softness * 0.5
    mask = _smoothstep(thresh - half_band, thresh + half_band, field)
    return np.clip(mask, 0.0, 1.0).astype(np.float32)


def _gen_countershade(
    params: Mapping[str, Any],
    size: tuple[int, int],
    rng: np.random.Generator,
) -> np.ndarray:
    """Dorsal / ventral smooth gradient with optional organic boundary wobble."""
    w, h = size
    direction = str(params.get("direction", "vertical"))
    midpoint = float(np.clip(params.get("midpoint", 0.50), 0.05, 0.95))
    softness = float(np.clip(params.get("softness", 0.35), 0.02, 1.0))
    invert = bool(params.get("invert", False))
    wobble = float(np.clip(params.get("wobble", 0.05), 0.0, 0.25))

    u = (np.arange(w, dtype=np.float32) + 0.5) / w
    v = (np.arange(h, dtype=np.float32) + 0.5) / h
    if direction == "horizontal":
        coord = np.broadcast_to(u[None, :], (h, w)).copy()
    else:
        coord = np.broadcast_to(v[:, None], (h, w)).copy()

    if wobble > 0.0:
        noise = _fbm_2d(h, w, base_freq=3.0, rng=rng, octaves=3, persistence=0.5, wrap=True)
        coord = coord + (noise - 0.5) * 2.0 * wobble

    half_span = softness * 0.5
    mask = _smoothstep(midpoint - half_span, midpoint + half_span, coord)
    if invert:
        mask = 1.0 - mask
    return np.clip(mask, 0.0, 1.0).astype(np.float32)


def _gen_saddle(
    params: Mapping[str, Any],
    size: tuple[int, int],
    rng: np.random.Generator,
) -> np.ndarray:
    """Dorsal saddle field with soft tapered edge and organic boundary variation."""
    w, h = size
    center_u = float(np.clip(params.get("center_u", 0.50), 0.0, 1.0))
    center_v = float(np.clip(params.get("center_v", 0.45), 0.0, 1.0))
    width_uv = float(np.clip(params.get("width", 0.58), 0.08, 1.5))
    height_uv = float(np.clip(params.get("height", 0.68), 0.08, 1.5))
    softness = float(np.clip(params.get("softness", 0.22), 0.02, 0.8))
    wobble = float(np.clip(params.get("wobble", 0.08), 0.0, 0.3))

    u = (np.arange(w, dtype=np.float32) + 0.5) / w
    v = (np.arange(h, dtype=np.float32) + 0.5) / h
    du = (u[None, :] - center_u) / (width_uv * 0.5)
    dv = (v[:, None] - center_v) / (height_uv * 0.5)
    dist = np.sqrt(du * du + dv * dv)

    if wobble > 0.0:
        noise = _fbm_2d(h, w, base_freq=4.0, rng=rng, octaves=3, persistence=0.5, wrap=True)
        dist = dist + (noise - 0.5) * 2.0 * wobble

    mask = 1.0 - _smoothstep(1.0 - softness, 1.0 + softness * 0.5, dist)
    return np.clip(mask, 0.0, 1.0).astype(np.float32)


# ---------------------------------------------------------------------------
# Public generation & compositing API
# ---------------------------------------------------------------------------


def generate_pattern(
    kind: str,
    params: Mapping[str, Any] | None = None,
    *,
    seed: int = 1,
    size: int | tuple[int, int] = 512,
    mirror: bool = False,
    normal_strength: float | None = None,
) -> SurfacePatternResult:
    """Generate a deterministic UV-space procedural surface pattern.

    Parameters
    ----------
    kind:
        One of :data:`PATTERN_KINDS` (scales, feathers, or coat markings).
    params:
        Optional pattern-specific parameters (``seed`` inside ``params`` is
        supported if ``seed`` is left at its default, matching
        ``generate_markings.py``).
    seed:
        Deterministic RNG seed. Identical ``(kind, seed, params, size, mirror)``
        always yields bit-identical arrays.
    size:
        Output resolution as ``int`` (square) or ``(width, height)`` tuple.
    mirror:
        If True, mirrors the generated pattern symmetrically across the
        sagittal UV plane (``u = 0.5``), including negating tangent-space
        normal ``X`` on the mirrored half.
    normal_strength:
        Optional override for height-to-normal strength. If provided on a
        marking pattern, also computes an OpenGL tangent-space normal map.
    """
    if kind not in PATTERN_KINDS:
        raise ValueError(f"unknown pattern kind {kind!r}; expected one of {PATTERN_KINDS}")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError(f"seed must be an int, got {seed!r}")

    wh = _parse_size(size)
    cfg = dict(params or {})
    if normal_strength is not None:
        cfg["normal_strength"] = float(normal_strength)

    rng = np.random.default_rng(seed)

    height: np.ndarray | None = None
    normal: np.ndarray | None = None

    if kind == "scales_hex":
        mask, height, normal = _gen_scales_hex(cfg, wh, rng)
    elif kind == "scales_diamond":
        mask, height, normal = _gen_scales_diamond(cfg, wh, rng)
    elif kind == "ventral_scutes":
        mask, height, normal = _gen_ventral_scutes(cfg, wh, rng)
    elif kind == "feathers_layered":
        mask, height, normal = _gen_feathers_layered(cfg, wh, rng)
    elif kind == "stripes":
        mask = _gen_stripes(cfg, wh, rng)
    elif kind == "rosettes":
        mask = _gen_spots_or_rosettes(cfg, wh, rng, rosettes=True)
    elif kind == "spots":
        mask = _gen_spots_or_rosettes(cfg, wh, rng, rosettes=False)
    elif kind == "piebald":
        mask = _gen_piebald(cfg, wh, rng)
    elif kind == "countershade":
        mask = _gen_countershade(cfg, wh, rng)
    elif kind == "saddle":
        mask = _gen_saddle(cfg, wh, rng)
    else:  # pragma: no cover - guarded above
        raise ValueError(f"unhandled pattern kind {kind!r}")

    if normal is None and normal_strength is not None and float(normal_strength) > 0.0:
        height = mask.copy()
        normal = height_to_normal_gl(height, strength=float(normal_strength), wrap=True)

    if mirror:
        mask = _mirror_scalar_uv(mask)
        if height is not None:
            height = _mirror_scalar_uv(height)
        if normal is not None:
            normal = _mirror_normal_uv(normal)

    return SurfacePatternResult(
        kind=kind,
        seed=seed,
        size=wh,
        params=cfg,
        mirror=bool(mirror),
        mask=mask,
        height=height,
        normal=normal,
    )


def composite_color(
    base: str | Sequence[int | float] | np.ndarray,
    mask: np.ndarray,
    mark_color: str | Sequence[int | float],
    *,
    opacity: float = 1.0,
) -> np.ndarray:
    """Composite a marking colour over a base RGB image or flat sRGB colour.

    Returns a ``uint8`` ``(H, W, 3)`` array.
    """
    m = np.clip(np.asarray(mask, dtype=np.float32), 0.0, 1.0) * float(np.clip(opacity, 0.0, 1.0))
    h, w = m.shape
    if isinstance(base, np.ndarray):
        base_arr = np.asarray(base, dtype=np.float32)
        if base_arr.shape != (h, w, 3):
            raise ValueError(f"base image shape {base_arr.shape} != mask shape {(h, w, 3)}")
    else:
        rgb = parse_color(base)
        base_arr = np.empty((h, w, 3), dtype=np.float32)
        base_arr[..., 0] = rgb[0]
        base_arr[..., 1] = rgb[1]
        base_arr[..., 2] = rgb[2]

    mark_rgb = np.array(parse_color(mark_color), dtype=np.float32)[None, None, :]
    out = base_arr * (1.0 - m[..., None]) + mark_rgb * m[..., None]
    return np.clip(np.rint(out), 0.0, 255.0).astype(np.uint8)


def composite_roughness(
    base_roughness: float | np.ndarray,
    mask: np.ndarray,
    mark_roughness: float,
    *,
    opacity: float = 1.0,
) -> np.ndarray:
    """Composite a layer's roughness over a scalar or ``(H, W)`` roughness map.

    Returns a ``float32`` ``(H, W)`` array clamped to ``[0.0, 1.0]``.
    """
    m = np.clip(np.asarray(mask, dtype=np.float32), 0.0, 1.0) * float(np.clip(opacity, 0.0, 1.0))
    if isinstance(base_roughness, np.ndarray):
        base_arr = np.asarray(base_roughness, dtype=np.float32)
        if base_arr.shape != m.shape:
            raise ValueError(f"base_roughness shape {base_arr.shape} != mask shape {m.shape}")
    else:
        base_arr = np.full(m.shape, float(base_roughness), dtype=np.float32)

    out = base_arr * (1.0 - m) + float(mark_roughness) * m
    return np.clip(out, 0.0, 1.0).astype(np.float32)


def composite_stack(
    base_color: str | Sequence[int | float],
    layers: Sequence[SurfacePatternLayer | Mapping[str, Any]],
    *,
    size: int | tuple[int, int] = 512,
    base_roughness: float = 0.55,
) -> tuple[np.ndarray, np.ndarray, np.ndarray | None]:
    """Resolve and composite an ordered stack of ``MARKINGS.md`` §3 layers.

    Layers are sorted by semantic stack order (``markings`` -> ``decals`` ->
    ``wear``), preserving array order within each stack.

    Returns ``(albedo_u8, roughness_f32, normal_gl_f32_or_none)``.
    """
    w, h = _parse_size(size)
    rgb = parse_color(base_color)
    albedo = np.empty((h, w, 3), dtype=np.uint8)
    albedo[..., 0] = rgb[0]
    albedo[..., 1] = rgb[1]
    albedo[..., 2] = rgb[2]

    roughness = np.full((h, w), float(np.clip(base_roughness, 0.0, 1.0)), dtype=np.float32)
    normal: np.ndarray | None = None

    parsed: list[SurfacePatternLayer] = [
        lyr if isinstance(lyr, SurfacePatternLayer) else SurfacePatternLayer.from_dict(lyr)
        for lyr in layers
    ]
    # Stable sort by semantic stack order (markings -> decals -> wear)
    ordered = sorted(parsed, key=lambda lyr: STACK_ORDER[lyr.stack])

    for lyr in ordered:
        res = generate_pattern(
            lyr.generator_kind,
            lyr.params,
            seed=lyr.seed,
            size=(w, h),
            mirror=lyr.mirror,
        )
        mark_col = lyr.params.get("colour", lyr.params.get("color"))
        if mark_col is not None:
            albedo = composite_color(albedo, res.mask, mark_col, opacity=lyr.opacity)
        if "roughness" in lyr.params:
            roughness = composite_roughness(
                roughness,
                res.mask,
                float(lyr.params["roughness"]),
                opacity=lyr.opacity,
            )
        if res.normal is not None:
            if normal is None:
                flat = np.zeros((h, w, 3), dtype=np.float32)
                flat[..., 2] = 1.0
                normal = blend_normals_whiteout(flat, res.normal, weight=lyr.opacity)
            else:
                normal = blend_normals_whiteout(normal, res.normal, weight=lyr.opacity)

    return albedo, roughness, normal
