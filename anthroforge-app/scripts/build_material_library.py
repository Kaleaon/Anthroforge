#!/usr/bin/env python3
"""Populate anthroforge-app/library/materials/ from calibrated research specs.

Sources:
- anthroforge-v2/materials-lab/materials.json (the 8 starter PBR records)
- anthroforge-v2/fur-craft/a12-shading/FUR_SHADING.md §6.1 (fur_card) and
  §6.2 (amendments to skin_furred_base)
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
APP = WS / "anthroforge-app"
sys.path.insert(0, str(APP))

from core.materials import MATERIAL_FORMAT, MATERIAL_INDEX_FORMAT, MaterialRegistry  # noqa: E402

LAB_JSON = WS / "anthroforge-v2" / "materials-lab" / "materials.json"
OUT_DIR = APP / "library" / "materials"

# FUR_SHADING.md §6.1 exact calibrated record for alpha-card/shell fur
FUR_CARD_RECORD = {
    "category": "fur",
    "display_name": "Fur — Card/Shell Coat (shaded)",
    "gltf_export": (
        "Base/rough + alpha MASK survive. Sheen -> KHR_materials_sheen; "
        "anisotropy -> KHR_materials_anisotropy (requires TANGENT attribute "
        "or normalTexture, else silently wrong — strip values if neither ships). "
        "rim_fuzz is DROPPED on export (engine-only, no glTF carrier)."
    ),
    "id": "fur_card",
    "intended_parts": [
        "all card/shell fur LODs — the visible coat surface (see fur prototype + fur-craft A8/A12)"
    ],
    "justification": (
        "Cards are not fibers: no cross-section, no interior, so fiber BCSDFs "
        "(Marschner/Principled Hair) cannot apply and do not export. The shippable "
        "fur look on a quad is two surface terms: a retroreflective microfiber sheen "
        "(the coat's grazing halo, physical and portable via KHR_materials_sheen) and "
        "an anisotropic GGX lobe (Kajiya-Kay's one surviving insight — direction "
        "matters — as KHR_materials_anisotropy, tangent from the card's strand-direction "
        "UVs). Base colour defaults are the A12 testbed coat and are MULTIPLIED by the "
        "card texture, which carries the root->tip gradient. Rim/fuzz is recorded only "
        "to fence it: additive, engine-side, default off — the A12 testbed shows a "
        "Mix-Shader rim deleting the shading it should soften."
    ),
    "normal": {
        "recipe": "none on the card itself — the lighting normal is the underlying surface normal (root-normal authoring rule for cards)",
        "source": "geometry (custom normals)",
        "strength": 0.0,
    },
    "pbr": {
        "alpha": {
            "cutoff": 0.45,
            "double_sided": True,
            "mode": "MASK",
            "note": "Blender: surface_render_method DITHERED. Babylon: alphaCutoff from glTF alphaMode; disable backface culling. Use MASK, not BLEND — sorting artifacts at card crossings are worse than a hard edge.",
            "source": "baseColor texture alpha channel",
        },
        "anisotropy": {
            "gltf": "KHR_materials_anisotropy: anisotropyStrength = strength, anisotropyRotation = rotation_rad, optional anisotropyTexture (RG = direction remapped [-1,1], B = strength)",
            "lod": "LOD0 full, LOD1 optional, LOD2+ off",
            "range": [0.3, 0.8],
            "rotation_rad": 0.0,
            "strength": 0.55,
            "tangent_source": "card UV: V axis along strand direction (authoring rule); bake a TANGENT attribute or ship a normalTexture so loaders can build MikkTSpace tangents",
        },
        "base_color": {
            "note": "Multiplied by the card texture (root->tip gradient lives in the texture). Species/character tint replaces these defaults.",
            "srgb_default": "#8a6844",
            "srgb_high": "#c39a68",
            "srgb_low": "#4c3520",
        },
        "coat": {"roughness": 0.4, "weight": 0.0},
        "ior": 1.45,
        "metallic": 0.0,
        "rim_fuzz": {
            "gltf": None,
            "recipe_babylon": "Node Material: Fresnel -> ramp 0.62..1.0 -> x guard tint -> ADD into PBR output. Or fold into sheen (preferred).",
            "recipe_cycles": "Fresnel (IOR 1.35) shaped by ramp 0.62->1.0, x guard tint, Emission strength <= 0.35, combined with Add Shader over the BSDF. NEVER a Mix Shader (A12 failure mode).",
            "status": "ENGINE-ONLY — no glTF representation; do not treat as portable",
            "strength_default": 0.0,
            "strength_max": 0.35,
            "warning": "Additive and non-physical: glows in dark scenes and double-counts the sheen halo. Ship only where the target has no sheen; production default <= 0.25 when on.",
        },
        "roughness": {"default": 0.85, "high": 0.92, "low": 0.8},
        "sheen": {
            "color_rule": "guard-hair highlight tint of the coat, never white",
            "gltf": "KHR_materials_sheen: sheenColorFactor = tint (linear) x weight; sheenRoughnessFactor = roughness; optional sheenColorTexture (sRGB) / sheenRoughnessTexture (alpha channel)",
            "roughness": 0.5,
            "weight": 0.6,
        },
        "specular_level": 0.35,
    },
    "shading_model": {
        "offline_strands": "Principled Hair (Chiang/Marschner family) — hero strand-groom renders only; non-exportable",
        "shipped_cards": "anisotropic GGX + Charlie sheen (this record)",
    },
    "textures_on_disk": [
        "anthroforge-v2/fur-craft/a12-shading/textures/fur_card_a12.png (testbed card texture, procedural)"
    ],
}

# FUR_SHADING.md §6.2 amendments for skin_furred_base
SKIN_FURRED_BASE_AMENDMENTS = {
    "anisotropy": {
        "strength": 0.3,
        "rotation_rad": 0.0,
        "tangent_source": "uv_flow (the record's strand-grain normal direction)",
        "gltf": "KHR_materials_anisotropy — same tangent requirement as fur_card",
    },
    "sheen": {
        "weight": 0.6,
        "roughness": 0.55,
        "note": "Sheen colour should be set to the coat's highlight tint (guard-hair colour), not white.",
        "gltf": "KHR_materials_sheen: sheenColorFactor = tint (linear) x weight; sheenRoughnessFactor = 0.55",
    },
}


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    lab = json.loads(LAB_JSON.read_text(encoding="utf-8"))
    source_materials = [copy.deepcopy(m) for m in lab["materials"]]
    for m in source_materials:
        if m["id"] == "skin_furred_base":
            m["pbr"]["anisotropy"] = copy.deepcopy(SKIN_FURRED_BASE_AMENDMENTS["anisotropy"])
            m["pbr"]["sheen"] = copy.deepcopy(SKIN_FURRED_BASE_AMENDMENTS["sheen"])
            m["gltf_export"] = (
                "Base/rough/sheen/anisotropy survive (sheen via KHR_materials_sheen, "
                "anisotropy via KHR_materials_anisotropy when TANGENT or normalTexture "
                "ships). The fur geometry itself is a separate system — this record is "
                "its calibrated undercoat floor."
            )
    source_materials.append(copy.deepcopy(FUR_CARD_RECORD))

    index_rows = []
    for entry in source_materials:
        mid = entry["id"]
        doc = {
            "format": MATERIAL_FORMAT,
            "version": 1,
            **entry,
            "provenance": {
                "source": (
                    "anthroforge-v2/fur-craft/a12-shading/FUR_SHADING.md §6.1"
                    if mid == "fur_card"
                    else (
                        "anthroforge-v2/materials-lab/materials.json + "
                        "anthroforge-v2/fur-craft/a12-shading/FUR_SHADING.md §6.2"
                        if mid == "skin_furred_base"
                        else "anthroforge-v2/materials-lab/materials.json"
                    )
                ),
                "generated_by": "anthroforge-app/scripts/build_material_library.py",
            },
        }
        out_path = OUT_DIR / f"{mid}.json"
        out_path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        index_rows.append(
            {
                "id": mid,
                "display_name": doc["display_name"],
                "category": doc["category"],
                "file": out_path.name,
            }
        )

    reg = MaterialRegistry.from_folder(OUT_DIR)
    assert len(reg) == 9, f"Expected 9 calibrated material records, got {len(reg)}"

    index_doc = {
        "format": MATERIAL_INDEX_FORMAT,
        "version": 1,
        "conventions": lab["conventions"],
        "provenance": "Generated from anthroforge-v2/materials-lab/materials.json and FUR_SHADING.md §6.",
        "materials": index_rows,
    }
    (OUT_DIR / "INDEX.json").write_text(
        json.dumps(index_doc, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {len(reg)} calibrated material records + INDEX.json to {OUT_DIR}")


if __name__ == "__main__":
    main()
