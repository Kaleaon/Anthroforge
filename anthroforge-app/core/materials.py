"""Calibrated PBR material registry and canonical library loader
(MATERIALS.md §1 + FUR_SHADING.md §6).

Supports both:
- ``MaterialRegistry`` loading per-record ``library/materials/<id>.json``
  files (format ``anthroforge.material``, version 1) and validating
  ``character.materials`` (skin, slots, and L1-L3 UV pattern layers).
- ``MaterialLibrary`` loading the bundled ``library/materials/materials.json``
  manifest (format ``anthroforge.materials``, version 1) for Studio PBR
  sync and biological PBR invariant checks.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import MaterialDataError, MaterialRecordError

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


MATERIAL_FORMAT = "anthroforge.material"
MATERIAL_INDEX_FORMAT = "anthroforge.material_index"

CATEGORIES = frozenset({
    "skin",
    "keratin_surface",
    "hard_tissue",
    "mucosa",
    "composite",
    "skin_variant",
    "fur",
})

# Unified anatomical region vocabulary (APP_BLUEPRINT §9.5 + MARKINGS.md §3).
MARKING_REGIONS = frozenset({
    "scalp",
    "head.top",
    "head.face",
    "muzzle",
    "cheeks",
    "ruff",
    "ears.inner",
    "ears.back",
    "torso.front",
    "torso.back",
    "arms",
    "legs",
    "tail",
    "pelvis",
    "hands",
    "feet",
})

LAYER_STACKS = ("markings", "decals", "wear")
LAYER_KINDS = frozenset({"preset", "generator", "decal", "painted"})
GENERATOR_KINDS = frozenset({
    "stripes",
    "rosettes",
    "spots",
    "piebald",
    "countershade",
    "saddle",
    "scales_hex",
    "scales_diamond",
    "ventral_scutes",
    "feathers_layered",
})
PUPIL_FAMILIES = frozenset({"round", "vertical_slit", "horizontal"})


def is_hex_color(value: Any) -> bool:
    return isinstance(value, str) and bool(_HEX_RE.match(value))


def srgb_hex_to_rgb01(hex_str: str) -> tuple[float, float, float]:
    """Parse '#RRGGBB' sRGB hex into 0..1 sRGB tuple."""
    if not is_hex_color(hex_str):
        raise ValueError(f"invalid sRGB hex colour: {hex_str!r}")
    r = int(hex_str[1:3], 16) / 255.0
    g = int(hex_str[3:5], 16) / 255.0
    b = int(hex_str[5:7], 16) / 255.0
    return (r, g, b)


def srgb_to_linear_channel(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def srgb_hex_to_linear(hex_str: str) -> tuple[float, float, float]:
    """Convert '#RRGGBB' authoring sRGB hex into glTF linear RGB."""
    r, g, b = srgb_hex_to_rgb01(hex_str)
    return (
        srgb_to_linear_channel(r),
        srgb_to_linear_channel(g),
        srgb_to_linear_channel(b),
    )


def _is_finite_num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _validate_pbr_block(pbr: Any, ctx: str, *, is_layer: bool = False) -> None:
    if not isinstance(pbr, dict):
        raise MaterialRecordError(f"{ctx}: field 'pbr' must be an object")

    metallic = pbr.get("metallic")
    if not _is_finite_num(metallic) or float(metallic) != 0.0:
        raise MaterialRecordError(
            f"{ctx}: field 'pbr.metallic' must be 0.0 (no living tissue is metallic; got {metallic!r})"
        )

    ior = pbr.get("ior")
    if not _is_finite_num(ior) or not (1.0 <= float(ior) <= 2.5):
        raise MaterialRecordError(f"{ctx}: field 'pbr.ior' must lie in [1.0, 2.5] (got {ior!r})")

    rough = pbr.get("roughness")
    if not isinstance(rough, dict):
        raise MaterialRecordError(f"{ctx}: field 'pbr.roughness' must be an object with low/default/high")
    for rk in ("low", "default", "high"):
        rv = rough.get(rk)
        if not _is_finite_num(rv) or not (0.0 <= float(rv) <= 1.0):
            raise MaterialRecordError(
                f"{ctx}: field 'pbr.roughness.{rk}' must lie in [0, 1] (got {rv!r})"
            )
    if not (float(rough["low"]) <= float(rough["default"]) <= float(rough["high"])):
        raise MaterialRecordError(
            f"{ctx}: field 'pbr.roughness' violates low <= default <= high ({rough})"
        )

    base_col = pbr.get("base_color")
    if not isinstance(base_col, dict):
        raise MaterialRecordError(f"{ctx}: field 'pbr.base_color' must be an object")
    if "srgb_default" in base_col and not is_hex_color(base_col["srgb_default"]):
        raise MaterialRecordError(
            f"{ctx}: field 'pbr.base_color.srgb_default' must be '#RRGGBB' (got {base_col['srgb_default']!r})"
        )
    for opt_hex in ("srgb_low", "srgb_high"):
        if opt_hex in base_col and not is_hex_color(base_col[opt_hex]):
            raise MaterialRecordError(
                f"{ctx}: field 'pbr.base_color.{opt_hex}' must be '#RRGGBB' (got {base_col[opt_hex]!r})"
            )
    if not is_layer and "srgb_default" not in base_col:
        raise MaterialRecordError(f"{ctx}: field 'pbr.base_color.srgb_default' is required")

    if "coat" in pbr:
        coat = pbr["coat"]
        if not isinstance(coat, dict):
            raise MaterialRecordError(f"{ctx}: field 'pbr.coat' must be an object")
        for ck in ("weight", "roughness"):
            cv = coat.get(ck)
            if not _is_finite_num(cv) or not (0.0 <= float(cv) <= 1.0):
                raise MaterialRecordError(f"{ctx}: field 'pbr.coat.{ck}' must lie in [0, 1]")

    if "sheen" in pbr:
        sheen = pbr["sheen"]
        if not isinstance(sheen, dict):
            raise MaterialRecordError(f"{ctx}: field 'pbr.sheen' must be an object")
        for sk in ("weight", "roughness"):
            sv = sheen.get(sk)
            if not _is_finite_num(sv) or not (0.0 <= float(sv) <= 1.0):
                raise MaterialRecordError(f"{ctx}: field 'pbr.sheen.{sk}' must lie in [0, 1]")

    if "anisotropy" in pbr:
        aniso = pbr["anisotropy"]
        if _is_finite_num(aniso):
            if not (0.0 <= float(aniso) <= 1.0):
                raise MaterialRecordError(f"{ctx}: field 'pbr.anisotropy' must lie in [0, 1]")
        elif isinstance(aniso, dict):
            st = aniso.get("strength")
            if not _is_finite_num(st) or not (0.0 <= float(st) <= 1.0):
                raise MaterialRecordError(
                    f"{ctx}: field 'pbr.anisotropy.strength' must lie in [0, 1]"
                )
            rot = aniso.get("rotation_rad", 0.0)
            if not _is_finite_num(rot):
                raise MaterialRecordError(
                    f"{ctx}: field 'pbr.anisotropy.rotation_rad' must be finite"
                )
        else:
            raise MaterialRecordError(f"{ctx}: field 'pbr.anisotropy' must be a number or object")

    if "alpha" in pbr:
        alpha = pbr["alpha"]
        if not isinstance(alpha, dict):
            raise MaterialRecordError(f"{ctx}: field 'pbr.alpha' must be an object")
        mode = alpha.get("mode")
        if mode not in ("OPAQUE", "MASK", "BLEND"):
            raise MaterialRecordError(f"{ctx}: field 'pbr.alpha.mode' invalid: {mode!r}")
        if mode == "MASK":
            cutoff = alpha.get("cutoff")
            if not _is_finite_num(cutoff) or not (0.0 < float(cutoff) < 1.0):
                raise MaterialRecordError(f"{ctx}: field 'pbr.alpha.cutoff' must lie in (0, 1)")

    if "rim_fuzz" in pbr:
        rf = pbr["rim_fuzz"]
        if not isinstance(rf, dict) or rf.get("strength_default") != 0.0:
            raise MaterialRecordError(
                f"{ctx}: field 'pbr.rim_fuzz.strength_default' must be 0.0 (FUR_SHADING.md §6.3)"
            )


@dataclass(frozen=True)
class MaterialRecord:
    """One validated calibrated PBR material record."""

    id: str
    display_name: str
    category: str
    intended_parts: tuple[str, ...]
    pbr: dict[str, Any]
    normal: dict[str, Any]
    layers: tuple[dict[str, Any], ...]
    gltf_export: str
    justification: str
    raw: dict[str, Any]

    @property
    def is_composite(self) -> bool:
        return self.category == "composite"

    def default_base_color_hex(self) -> str:
        if self.is_composite:
            # Default amber iris swatch from MATERIALS.md §3.6
            return "#c78a2d"
        return str(self.pbr["base_color"]["srgb_default"])

    def default_roughness(self) -> float:
        if self.is_composite:
            return float(self.layers[0]["pbr"]["roughness"]["default"])
        return float(self.pbr["roughness"]["default"])

    def ior(self) -> float:
        if self.is_composite:
            return float(self.layers[-1]["pbr"]["ior"])
        return float(self.pbr["ior"])

    def specular_level(self) -> float:
        if self.is_composite:
            return 0.5
        return float(self.pbr.get("specular_level", 0.5))

    def coat_weight(self) -> float:
        if self.is_composite:
            best_lyr = max(
                self.layers,
                key=lambda lyr: float(lyr.get("pbr", {}).get("coat", {}).get("weight", 0.0)),
            )
            return float(best_lyr.get("pbr", {}).get("coat", {}).get("weight", 0.0))
        return float(self.pbr.get("coat", {}).get("weight", 0.0))

    def coat_roughness(self) -> float:
        if self.is_composite:
            best_lyr = max(
                self.layers,
                key=lambda lyr: float(lyr.get("pbr", {}).get("coat", {}).get("weight", 0.0)),
            )
            return float(best_lyr.get("pbr", {}).get("coat", {}).get("roughness", 0.1))
        return float(self.pbr.get("coat", {}).get("roughness", 0.4))

    def sheen_weight(self) -> float:
        if self.is_composite:
            return 0.0
        return float(self.pbr.get("sheen", {}).get("weight", 0.0))

    def sheen_roughness(self) -> float:
        if self.is_composite:
            return 0.0
        return float(self.pbr.get("sheen", {}).get("roughness", 0.5))

    def anisotropy_strength(self) -> float:
        if self.is_composite:
            return 0.0
        aniso = self.pbr.get("anisotropy", 0.0)
        if isinstance(aniso, dict):
            return float(aniso.get("strength", 0.0))
        return float(aniso)

    def anisotropy_rotation_rad(self) -> float:
        if self.is_composite:
            return 0.0
        aniso = self.pbr.get("anisotropy", 0.0)
        if isinstance(aniso, dict):
            return float(aniso.get("rotation_rad", 0.0))
        return 0.0

    def transmission_weight(self) -> float:
        if self.is_composite:
            # On single-mesh eyeballs (e.g. hm08 helper-*-eye), layers[0] (iris_sclera_ball
            # with wet clearcoat) applies; transmission belongs only to a separate cornea shell.
            tr0 = self.layers[0].get("pbr", {}).get("transmission")
            if isinstance(tr0, dict) and "weight" in tr0:
                return float(tr0["weight"])
            return 0.0
        tr = self.pbr.get("transmission")
        if isinstance(tr, dict):
            return float(tr.get("weight", 0.0))
        return 0.0

    def cornea_transmission_weight(self) -> float:
        if self.is_composite:
            for lyr in self.layers:
                tr = lyr.get("pbr", {}).get("transmission")
                if isinstance(tr, dict) and "weight" in tr:
                    return float(tr["weight"])
        return self.transmission_weight()

    def alpha_mode(self) -> str:
        if self.is_composite:
            return "OPAQUE"
        return str(self.pbr.get("alpha", {}).get("mode", "OPAQUE"))

    def alpha_cutoff(self) -> float | None:
        if self.alpha_mode() != "MASK":
            return None
        return float(self.pbr["alpha"]["cutoff"])

    def double_sided(self) -> bool:
        if self.is_composite:
            return False
        return bool(self.pbr.get("alpha", {}).get("double_sided", False))

    def normal_strength(self) -> float:
        return float(self.normal.get("strength", 0.0))


def load_material_record(path: str | Path) -> MaterialRecord:
    """Parse and validate one ``anthroforge.material`` JSON record."""
    p = Path(path)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MaterialRecordError(f"{p}: unreadable JSON ({exc})") from exc
    if not isinstance(data, dict):
        raise MaterialRecordError(f"{p}: material record must be a JSON object")
    if data.get("format") != MATERIAL_FORMAT:
        raise MaterialRecordError(
            f"{p}: field 'format': expected {MATERIAL_FORMAT!r}, got {data.get('format')!r}"
        )
    if data.get("version") != 1:
        raise MaterialRecordError(
            f"{p}: field 'version': unsupported version {data.get('version')!r} (supported: 1)"
        )
    mid = data.get("id")
    if not isinstance(mid, str) or not mid:
        raise MaterialRecordError(f"{p}: field 'id' must be a non-empty string")
    if mid != p.stem:
        raise MaterialRecordError(
            f"{p}: filename stem {p.stem!r} does not match record id {mid!r}"
        )
    cat = data.get("category")
    if cat not in CATEGORIES:
        raise MaterialRecordError(
            f"{p}: field 'category': unknown category {cat!r} (allowed: {sorted(CATEGORIES)})"
        )
    dname = data.get("display_name")
    if not isinstance(dname, str) or not dname:
        raise MaterialRecordError(f"{p}: field 'display_name' must be a non-empty string")
    parts = data.get("intended_parts")
    if not isinstance(parts, list) or not parts or not all(isinstance(x, str) for x in parts):
        raise MaterialRecordError(f"{p}: field 'intended_parts' must be a non-empty list of strings")

    normal = data.get("normal")
    if not isinstance(normal, dict) or not _is_finite_num(normal.get("strength", 0.0)):
        raise MaterialRecordError(f"{p}: field 'normal' must be an object with numeric strength")

    layers_raw = data.get("layers", [])
    pbr_raw = data.get("pbr", {})
    if cat == "composite":
        if not isinstance(layers_raw, list) or len(layers_raw) < 2:
            raise MaterialRecordError(f"{p}: composite material must declare >= 2 'layers'")
        for idx, lyr in enumerate(layers_raw):
            if not isinstance(lyr, dict) or not isinstance(lyr.get("role"), str):
                raise MaterialRecordError(f"{p}: layers[{idx}] must be an object with 'role'")
            _validate_pbr_block(lyr.get("pbr"), f"{p}: layers[{idx}]", is_layer=True)
    else:
        _validate_pbr_block(pbr_raw, str(p), is_layer=False)
        if mid == "fur_card" and pbr_raw.get("alpha", {}).get("mode") != "MASK":
            raise MaterialRecordError(f"{p}: fur_card must declare pbr.alpha.mode == 'MASK'")

    return MaterialRecord(
        id=mid,
        display_name=dname,
        category=cat,
        intended_parts=tuple(parts),
        pbr=dict(pbr_raw) if isinstance(pbr_raw, dict) else {},
        normal=dict(normal),
        layers=tuple(layers_raw) if isinstance(layers_raw, list) else (),
        gltf_export=str(data.get("gltf_export", "")),
        justification=str(data.get("justification", "")),
        raw=data,
    )


class MaterialRegistry:
    """All calibrated PBR material records loaded from ``library/materials/``."""

    def __init__(self, records: dict[str, MaterialRecord]):
        self._records = dict(records)

    @classmethod
    def from_folder(cls, folder: str | Path) -> MaterialRegistry:
        folder = Path(folder)
        if not folder.is_dir():
            raise MaterialRecordError(f"material folder not found: {folder}")
        records: dict[str, MaterialRecord] = {}
        for path in sorted(folder.glob("*.json")):
            if path.name in ("INDEX.json", "materials.json"):
                continue
            rec = load_material_record(path)
            records[rec.id] = rec
        if not records:
            raise MaterialRecordError(f"no material records found in {folder}")
        return cls(records)

    def ids(self) -> list[str]:
        return sorted(self._records)

    def __len__(self) -> int:
        return len(self._records)

    def __contains__(self, material_id: str) -> bool:
        return material_id in self._records

    def find(self, material_id: str) -> MaterialRecord | None:
        return self._records.get(material_id)

    def get(self, material_id: str) -> MaterialRecord:
        rec = self._records.get(material_id)
        if rec is None:
            raise MaterialRecordError(
                f"unknown material id: {material_id!r} (registry holds {self.ids()})"
            )
        return rec

    @staticmethod
    def _validate_region_token(token: Any) -> bool:
        if not isinstance(token, str) or not token:
            return False
        if token == "all":
            return True
        if token.endswith(".*"):
            prefix = token[:-1]
            return any(r.startswith(prefix) for r in MARKING_REGIONS)
        return token in MARKING_REGIONS

    def validate_character_materials(self, materials: Any) -> list[str]:
        """Validate a character's ``materials`` section against this registry.

        Returns a list of named error messages (empty list == valid).
        Accepts empty ``{}`` (default untextured/library-default character)
        and legacy web ``colors`` bags, while strictly validating ``skin``,
        ``slots``, and ``layers`` (MARKINGS.md §3).
        """
        errors: list[str] = []
        if not isinstance(materials, dict):
            return ["field 'materials' must be an object"]
        if not materials:
            return errors

        allowed_keys = {"skin", "slots", "layers", "colors", "note"}
        unknown_top = sorted(set(materials) - allowed_keys)
        if unknown_top:
            errors.append(
                f"materials: unknown section(s) {unknown_top} (allowed: {sorted(allowed_keys)})"
            )

        colors = materials.get("colors")
        if colors is not None:
            if not isinstance(colors, dict):
                errors.append("materials.colors: must be an object")
            else:
                for ck, cv in colors.items():
                    if cv is not None and not is_hex_color(cv):
                        errors.append(f"materials.colors.{ck}: expected '#RRGGBB', got {cv!r}")

        skin = materials.get("skin")
        if skin is not None:
            if not isinstance(skin, dict):
                errors.append("materials.skin: must be an object")
            else:
                mid = skin.get("material")
                if mid is not None and mid not in self._records:
                    errors.append(
                        f"materials.skin.material: unknown material id {mid!r} "
                        f"(not in the material registry)"
                    )
                for hex_field in ("base", "sheen_tint"):
                    if hex_field in skin and skin[hex_field] is not None:
                        if not is_hex_color(skin[hex_field]):
                            errors.append(
                                f"materials.skin.{hex_field}: expected '#RRGGBB', got {skin[hex_field]!r}"
                            )
                for num_field in ("roughness", "coat_weight"):
                    if num_field in skin and skin[num_field] is not None:
                        v = skin[num_field]
                        if not _is_finite_num(v) or not (0.0 <= float(v) <= 1.0):
                            errors.append(
                                f"materials.skin.{num_field}: must lie in [0, 1], got {v!r}"
                            )

        slots = materials.get("slots")
        if slots is not None:
            if not isinstance(slots, dict):
                errors.append("materials.slots: must be an object mapping slot -> override")
            else:
                for slot_name, spec in slots.items():
                    if not isinstance(spec, dict):
                        errors.append(f"materials.slots.{slot_name}: must be an object")
                        continue
                    mid = spec.get("material")
                    if not isinstance(mid, str) or mid not in self._records:
                        errors.append(
                            f"materials.slots.{slot_name}.material: unknown material id {mid!r} "
                            f"(not in the material registry)"
                        )
                    for hex_field in ("base", "iris_base", "sheen_tint"):
                        if hex_field in spec and spec[hex_field] is not None:
                            if not is_hex_color(spec[hex_field]):
                                errors.append(
                                    f"materials.slots.{slot_name}.{hex_field}: expected '#RRGGBB', "
                                    f"got {spec[hex_field]!r}"
                                )
                    if "pupil" in spec and spec["pupil"] is not None:
                        if spec["pupil"] not in PUPIL_FAMILIES:
                            errors.append(
                                f"materials.slots.{slot_name}.pupil: unknown pupil family "
                                f"{spec['pupil']!r} (allowed: {sorted(PUPIL_FAMILIES)})"
                            )
                    for num_field in ("roughness", "coat_weight", "anisotropy_strength"):
                        if num_field in spec and spec[num_field] is not None:
                            v = spec[num_field]
                            if not _is_finite_num(v) or not (0.0 <= float(v) <= 1.0):
                                errors.append(
                                    f"materials.slots.{slot_name}.{num_field}: must lie in [0, 1], "
                                    f"got {v!r}"
                                )
                    # Standing rule (MATERIALS.md §3.7): never ship mouth interiors with coat 0
                    if mid == "tongue_mouth" and "coat_weight" in spec and spec["coat_weight"] == 0:
                        errors.append(
                            f"materials.slots.{slot_name}.coat_weight: tongue_mouth cannot ship with coat 0"
                        )

        layers = materials.get("layers")
        if layers is not None:
            if not isinstance(layers, list):
                errors.append("materials.layers: must be a list of layer objects")
            else:
                last_stack_order = -1
                seen_ids: set[str] = set()
                for idx, lyr in enumerate(layers):
                    pfx = f"materials.layers[{idx}]"
                    if not isinstance(lyr, dict):
                        errors.append(f"{pfx}: must be an object")
                        continue
                    lid = lyr.get("id")
                    if not isinstance(lid, str) or not lid:
                        errors.append(f"{pfx}.id: must be a non-empty string")
                    elif lid in seen_ids:
                        errors.append(f"{pfx}.id: duplicate layer id {lid!r}")
                    else:
                        seen_ids.add(lid)

                    stack = lyr.get("stack")
                    if stack not in LAYER_STACKS:
                        errors.append(
                            f"{pfx}.stack: expected one of {list(LAYER_STACKS)}, got {stack!r}"
                        )
                    else:
                        s_ord = LAYER_STACKS.index(stack)
                        if s_ord < last_stack_order:
                            errors.append(
                                f"{pfx}.stack: stack order violation ({stack!r} after "
                                f"{LAYER_STACKS[last_stack_order]!r}; required markings -> decals -> wear)"
                            )
                        last_stack_order = max(last_stack_order, s_ord)

                    kind = lyr.get("kind")
                    if kind not in LAYER_KINDS:
                        errors.append(
                            f"{pfx}.kind: expected one of {sorted(LAYER_KINDS)}, got {kind!r}"
                        )

                    opacity = lyr.get("opacity", 1.0)
                    if not _is_finite_num(opacity) or not (0.0 <= float(opacity) <= 1.0):
                        errors.append(f"{pfx}.opacity: must lie in [0, 1], got {opacity!r}")

                    if "mirror" in lyr and not isinstance(lyr["mirror"], bool):
                        errors.append(f"{pfx}.mirror: must be a boolean")

                    if "material" in lyr and lyr["material"] is not None:
                        if lyr["material"] not in self._records:
                            errors.append(
                                f"{pfx}.material: unknown material id {lyr['material']!r}"
                            )

                    if "colour" in lyr and lyr["colour"] is not None:
                        if not is_hex_color(lyr["colour"]):
                            errors.append(
                                f"{pfx}.colour: expected '#RRGGBB', got {lyr['colour']!r}"
                            )

                    if "regions" in lyr and lyr["regions"] is not None:
                        regs = lyr["regions"]
                        if not isinstance(regs, list) or not regs:
                            errors.append(f"{pfx}.regions: must be a non-empty list")
                        else:
                            bad_regs = [r for r in regs if not self._validate_region_token(r)]
                            if bad_regs:
                                errors.append(
                                    f"{pfx}.regions: unknown region(s) {bad_regs}"
                                )

                    if kind == "generator":
                        gen = lyr.get("generator")
                        if not isinstance(gen, dict):
                            errors.append(f"{pfx}.generator: must be an object")
                        else:
                            gkind = gen.get("kind")
                            if gkind not in GENERATOR_KINDS:
                                errors.append(
                                    f"{pfx}.generator.kind: unknown generator {gkind!r} "
                                    f"(allowed: {sorted(GENERATOR_KINDS)})"
                                )
                            params = gen.get("params", {})
                            if not isinstance(params, dict):
                                errors.append(f"{pfx}.generator.params: must be an object")
                            elif "colour" in params and not is_hex_color(params["colour"]):
                                errors.append(
                                    f"{pfx}.generator.params.colour: expected '#RRGGBB', "
                                    f"got {params['colour']!r}"
                                )
                    elif kind == "decal":
                        dec = lyr.get("decal")
                        if not isinstance(dec, dict):
                            errors.append(f"{pfx}.decal: must be an object")
                        else:
                            if not isinstance(dec.get("texture"), str) or not dec.get("texture"):
                                errors.append(f"{pfx}.decal.texture: must be a non-empty string")
                            anc = dec.get("anchor_region")
                            if anc is not None and not self._validate_region_token(anc):
                                errors.append(
                                    f"{pfx}.decal.anchor_region: unknown region {anc!r}"
                                )
                            uvt = dec.get("uv_transform")
                            if not isinstance(uvt, dict):
                                errors.append(f"{pfx}.decal.uv_transform: must be an object")
                            else:
                                pos = uvt.get("pos")
                                scale = uvt.get("scale")
                                rot = uvt.get("rot_deg", 0.0)
                                if (
                                    not isinstance(pos, list)
                                    or len(pos) != 2
                                    or not all(_is_finite_num(v) for v in pos)
                                ):
                                    errors.append(f"{pfx}.decal.uv_transform.pos: must be [u, v]")
                                if (
                                    not isinstance(scale, list)
                                    or len(scale) != 2
                                    or not all(_is_finite_num(v) and float(v) > 0 for v in scale)
                                ):
                                    errors.append(
                                        f"{pfx}.decal.uv_transform.scale: must be positive [su, sv]"
                                    )
                                if not _is_finite_num(rot):
                                    errors.append(
                                        f"{pfx}.decal.uv_transform.rot_deg: must be finite"
                                    )
                            if "colour" in dec and dec["colour"] is not None:
                                if not is_hex_color(dec["colour"]):
                                    errors.append(
                                        f"{pfx}.decal.colour: expected '#RRGGBB', got {dec['colour']!r}"
                                    )
                    elif kind == "preset":
                        if not isinstance(lyr.get("preset"), str) or not lyr.get("preset"):
                            errors.append(f"{pfx}.preset: must be a non-empty string")
                    elif kind == "painted":
                        if not isinstance(lyr.get("mask"), str) or not lyr.get("mask"):
                            errors.append(f"{pfx}.mask: must be a non-empty string")

        return errors
