"""Material data — calibrated PBR material records as app data.

Loads and validates ``library/materials/materials.json`` (promoted from
``MATERIALS.md`` / ``materials-lab/materials.json`` plus ``FUR_SHADING.md``
section 6 ``fur_card`` and ``skin_furred_base`` glTF amendments).

Enforces the core biological PBR invariants:
- All 8 starter avatar slots + ``fur_card`` are present.
- Every organic / fur record keeps ``metallic == 0.0`` (wetness is driven
  by ``coat``, never metallic weight).
- Composite ``eye`` carries ``iris_sclera_ball`` and ``cornea_shell``
  layers with ``cornea_shell`` IOR ``1.376`` and transmission ``1.0``.
- ``teeth_enamel`` defaults to ``#e9e1cd`` and ``nose_leather`` to
  ``#3a2a26``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .errors import MaterialDataError

STARTER_AVATAR_SLOTS = (
    "skin_smooth",
    "skin_furred_base",
    "nose_leather",
    "teeth_enamel",
    "claw_keratin",
    "eye",
    "tongue_mouth",
    "scar_tissue",
)

REQUIRED_MATERIAL_IDS = frozenset((*STARTER_AVATAR_SLOTS, "fur_card"))
_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def srgb_channel_to_linear(c: float) -> float:
    """Convert an sRGB channel in [0, 1] to IEC 61966-2-1 linear light."""
    c = max(0.0, min(1.0, float(c)))
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def hex_to_linear_rgb(hex_color: str) -> tuple[float, float, float]:
    """Convert a 6-digit ``#rrggbb`` sRGB string to linear ``(r, g, b)``."""
    if not isinstance(hex_color, str) or not _HEX_RE.match(hex_color):
        raise MaterialDataError(f"invalid sRGB hex colour: {hex_color!r}")
    r = int(hex_color[1:3], 16) / 255.0
    g = int(hex_color[3:5], 16) / 255.0
    b = int(hex_color[5:7], 16) / 255.0
    return (
        srgb_channel_to_linear(r),
        srgb_channel_to_linear(g),
        srgb_channel_to_linear(b),
    )


def _check_pbr_block(pbr: dict, label: str, source: str) -> None:
    def fail(msg: str) -> MaterialDataError:
        return MaterialDataError(f"{source}: material {label}: {msg}")

    if not isinstance(pbr, dict):
        raise fail("field 'pbr' must be an object")
    metallic = pbr.get("metallic")
    if not isinstance(metallic, (int, float)) or isinstance(metallic, bool):
        raise fail("field 'pbr.metallic' must be a number")
    if float(metallic) != 0.0:
        raise fail(f"field 'pbr.metallic' must be 0.0 for organic/fur materials, got {metallic}")

    rough = pbr.get("roughness")
    if not isinstance(rough, dict) or not isinstance(rough.get("default"), (int, float)):
        raise fail("field 'pbr.roughness.default' must be a number")
    if not (0.0 <= float(rough["default"]) <= 1.0):
        raise fail(f"field 'pbr.roughness.default' {rough['default']} outside [0, 1]")

    ior = pbr.get("ior")
    if not isinstance(ior, (int, float)) or float(ior) < 1.0:
        raise fail(f"field 'pbr.ior' must be >= 1.0, got {ior!r}")


def _validate_record(rec: dict, source: str) -> None:
    mid = rec.get("id")
    if not isinstance(mid, str) or not mid:
        raise MaterialDataError(f"{source}: material record missing string 'id'")

    if rec.get("category") == "composite":
        layers = rec.get("layers")
        if not isinstance(layers, list) or len(layers) < 2:
            raise MaterialDataError(
                f"{source}: material {mid!r}: composite material requires >= 2 'layers'"
            )
        roles = {}
        for layer in layers:
            role = layer.get("role")
            if not isinstance(role, str) or not role:
                raise MaterialDataError(f"{source}: material {mid!r}: layer missing 'role'")
            _check_pbr_block(layer.get("pbr"), f"{mid}.{role}", source)
            roles[role] = layer
        if mid == "eye":
            if "iris_sclera_ball" not in roles or "cornea_shell" not in roles:
                raise MaterialDataError(
                    f"{source}: material 'eye': expected roles 'iris_sclera_ball' and 'cornea_shell'"
                )
            cornea_pbr = roles["cornea_shell"]["pbr"]
            if abs(float(cornea_pbr["ior"]) - 1.376) > 1e-6:
                raise MaterialDataError(
                    f"{source}: material 'eye.cornea_shell': expected ior 1.376, got {cornea_pbr['ior']}"
                )
            trans = cornea_pbr.get("transmission", {})
            if float(trans.get("weight", 0.0)) != 1.0:
                raise MaterialDataError(
                    f"{source}: material 'eye.cornea_shell': expected transmission.weight 1.0"
                )
        return

    pbr = rec.get("pbr")
    _check_pbr_block(pbr, repr(mid), source)
    base = pbr.get("base_color", {})
    srgb_def = base.get("srgb_default")
    if not isinstance(srgb_def, str) or not _HEX_RE.match(srgb_def):
        raise MaterialDataError(
            f"{source}: material {mid!r}: field 'pbr.base_color.srgb_default' must be #rrggbb"
        )
    if mid == "teeth_enamel" and srgb_def.lower() != "#e9e1cd":
        raise MaterialDataError(
            f"{source}: material 'teeth_enamel': expected #e9e1cd, got {srgb_def!r}"
        )
    if mid == "nose_leather" and srgb_def.lower() != "#3a2a26":
        raise MaterialDataError(
            f"{source}: material 'nose_leather': expected #3a2a26, got {srgb_def!r}"
        )
    if mid == "fur_card":
        alpha = pbr.get("alpha", {})
        if alpha.get("mode") != "MASK" or abs(float(alpha.get("cutoff", 0.0)) - 0.45) > 1e-6:
            raise MaterialDataError(
                f"{source}: material 'fur_card': expected alpha mode 'MASK' with cutoff 0.45"
            )


class MaterialLibrary:
    """Calibrated PBR material records loaded from ``library/materials/``."""

    def __init__(self, folder: str | Path):
        folder = Path(folder)
        if not folder.is_dir():
            raise MaterialDataError(f"materials folder not found: {folder}")
        path = folder / "materials.json"
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise MaterialDataError(f"{path}: unreadable JSON ({exc})") from exc

        if doc.get("format") != "anthroforge.materials":
            raise MaterialDataError(
                f"{path}: field 'format': expected 'anthroforge.materials', got {doc.get('format')!r}"
            )
        version = doc.get("version", doc.get("format_version"))
        if version != 1:
            raise MaterialDataError(
                f"{path}: unsupported version {version!r} (supported: 1)"
            )
        records = doc.get("materials")
        if not isinstance(records, list) or not records:
            raise MaterialDataError(f"{path}: field 'materials' must be a non-empty list")

        by_id: dict[str, dict] = {}
        for rec in records:
            if not isinstance(rec, dict):
                raise MaterialDataError(f"{path}: material entry must be an object")
            _validate_record(rec, str(path))
            mid = rec["id"]
            if mid in by_id:
                raise MaterialDataError(f"{path}: duplicate material id {mid!r}")
            by_id[mid] = rec

        missing = sorted(REQUIRED_MATERIAL_IDS - set(by_id))
        if missing:
            raise MaterialDataError(f"{path}: missing required material ids: {missing}")

        self._doc = doc
        self._materials = by_id

    def material_ids(self) -> list[str]:
        return sorted(self._materials)

    def starter_slot_ids(self) -> tuple[str, ...]:
        return STARTER_AVATAR_SLOTS

    def material(self, material_id: str) -> dict:
        rec = self._materials.get(material_id)
        if rec is None:
            raise MaterialDataError(
                f"unknown material id: {material_id!r} (library holds {self.material_ids()})"
            )
        return rec
