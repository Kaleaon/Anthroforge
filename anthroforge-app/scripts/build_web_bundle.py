#!/usr/bin/env python3
"""Offline web bundle publisher for AnthroForge.

Packages canonical Core data for offline browser use (Telegram Mini App and
AnthroForge 3D Pro V2, with zero live backend required):
  1. telegram-miniapp/presets.js        — all 15 canonical presets + AF1- share codes
  2. telegram-miniapp/library_bundle.js — 110 slider definitions, 8 coupling rules,
                                          fur coat profiles, and morph pack descriptors
  3. Optional float32 LIN/SAG morph-pack GLBs per base mesh (via --emit-morph-packs)

Usage:
    python3 scripts/build_web_bundle.py
    python3 scripts/build_web_bundle.py --emit-morph-packs /path/to/out
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from core.build import Library
from core.geometry import export_web_morph_pack_glb

# Sliders that drive composite geometry via couplings or fallback even if they
# do not carry a direct per-base vertex target instance.
COMPOSITE_GEOMETRY_DRIVERS = frozenset({
    "body.tissue.level",
    "body.tissue.distribution",
    "body.belly.pot",
    "body.himbo.torso_belly",
})


def _extract_fur_palette(profile_dict: dict) -> dict:
    """Summarise a fur species profile into compact coat colors and metrics."""
    regions = profile_dict.get("regions") or {}

    def _colour(region_name: str, key: str, fallback: str) -> str:
        reg = regions.get(region_name) or {}
        col = reg.get("colour") or {}
        val = col.get(key)
        return str(val) if isinstance(val, str) and val else fallback

    torso_back = regions.get("torso.back") or {}
    ruff = regions.get("ruff") or {}
    return {
        "profile": profile_dict.get("profile", ""),
        "primary": _colour("torso.back", "tip", _colour("torso.front", "tip", "#8a7866")),
        "root": _colour("torso.back", "root", "#3d332c"),
        "secondary": _colour("torso.front", "tip", "#b8a894"),
        "accent": _colour("ruff", "tip", _colour("cheeks", "tip", "#9c8d7a")),
        "muzzle": _colour("muzzle", "tip", "#8d8378"),
        "ears_inner": _colour("ears.inner", "tip", "#b3a893"),
        "pattern": (torso_back.get("colour") or {}).get("pattern", "solid"),
        "density": float(torso_back.get("density", 0.75)),
        "length_m": float(torso_back.get("length_m", 0.04)),
        "ruff_length_m": float(ruff.get("length_m", 0.06)),
    }


def build_presets_payload(library_dir: Path) -> dict:
    """Build the full 15-preset catalog from library/presets/INDEX.json."""
    index_path = library_dir / "presets" / "INDEX.json"
    index_data = json.loads(index_path.read_text(encoding="utf-8"))
    out_presets = []
    for entry in index_data.get("presets", []):
        pfile = library_dir / "presets" / entry["file"]
        char_data = json.loads(pfile.read_text(encoding="utf-8"))
        sp = char_data.get("species_preset") or {}
        fur = char_data.get("fur") or {}
        out_presets.append({
            "id": entry["id"],
            "name": entry["name"],
            "file": entry["file"],
            "sliders_set": int(entry.get("sliders_set", len(char_data.get("sliders") or {}))),
            "species": sp.get("species") or "",
            "preset_id": sp.get("preset_id") or "",
            "base": char_data.get("base") or "makehuman_hm08",
            "export_scale": float(sp["export_scale"]) if isinstance(sp.get("export_scale"), (int, float)) else 1.0,
            "height_cm": float(sp["height_cm"]) if isinstance(sp.get("height_cm"), (int, float)) else None,
            "fur_profile": fur.get("profile") or "",
            "share_code": entry["share_code"],
        })
    return {"presets": out_presets}


def build_library_bundle_payload(
    library_dir: Path,
    *,
    morph_packs_dir: Path | None = None,
) -> tuple[dict, list[dict]]:
    """Package 110 sliders, 8 couplings, fur coat profiles, and optional morph packs."""
    lib = Library.load(library_dir)
    sliders = lib.sliders
    couplings = lib.couplings
    bases = lib.bases

    slider_entries = {}
    for sid in sliders.ids():
        rec = sliders.get(sid)
        inst_bases = sorted((rec.instances or {}).keys())
        is_composite = sid in COMPOSITE_GEOMETRY_DRIVERS
        non_geom = (len(inst_bases) == 0) and (not is_composite)
        slider_entries[sid] = {
            "id": rec.id,
            "label": rec.label,
            "group": rec.group,
            "min": rec.range_min,
            "max": rec.range_max,
            "default": rec.default,
            "safe_min": rec.safe_min,
            "safe_max": rec.safe_max,
            "units": rec.units,
            "instanced_bases": inst_bases,
            "composite_driver": is_composite,
            "non_geometric": non_geom,
            "licence_tier": rec.licence_tier,
        }

    coupling_entries = []
    for cid in couplings.ids():
        rec = couplings._records[cid]
        coupling_entries.append({
            "id": rec.id,
            "kind": rec.kind,
            "stage": rec.stage,
            "label": rec.label,
            "params": rec.params,
        })

    fur_raw = json.loads((library_dir / "fur" / "species_profiles.json").read_text(encoding="utf-8"))
    fur_profiles = {}
    for pid, pdata in sorted((fur_raw.get("profiles") or {}).items()):
        fur_profiles[pid] = _extract_fur_palette(pdata)

    morph_pack_manifest = []
    workspace_root = library_dir.parent.parent
    for base_id in bases.ids():
        base_rec = bases.record(base_id)
        if base_rec.get("kind") == "head" or "head" in base_id:
            continue
        pack_info = {
            "base_id": base_id,
            "format": "gltf2.float32.lin_sag",
            "file": f"{base_id}.morph_pack.glb",
            "sliders": sorted(
                sid for sid in sliders.ids()
                if base_id in (sliders.get(sid).instances or {})
            ),
        }
        if morph_packs_dir is not None:
            morph_packs_dir.mkdir(parents=True, exist_ok=True)
            out_glb = morph_packs_dir / pack_info["file"]
            base_mesh = bases.load(base_id)
            _, target_names = export_web_morph_pack_glb(
                out_glb,
                base_mesh,
                sliders,
                workspace_root,
            )
            digest = hashlib.sha256(out_glb.read_bytes()).hexdigest()[:16]
            pack_info["targets"] = list(target_names)
            pack_info["target_count"] = len(target_names)
            pack_info["bytes"] = out_glb.stat().st_size
            pack_info["sha256_16"] = digest
        morph_pack_manifest.append(pack_info)

    bundle = {
        "format": "anthroforge.web_library_bundle",
        "version": 1,
        "counts": {
            "sliders": len(slider_entries),
            "couplings": len(coupling_entries),
            "fur_profiles": len(fur_profiles),
            "morph_packs": len(morph_pack_manifest),
        },
        "sliders": slider_entries,
        "couplings": coupling_entries,
        "fur_profiles": fur_profiles,
        "morph_packs": morph_pack_manifest,
    }
    return bundle, morph_pack_manifest


def write_js_iife(out_path: Path, header_comment: str, global_name: str, payload: dict) -> None:
    """Write a classic browser + CommonJS UMD/IIFE JS file."""
    body = json.dumps(payload, indent=2, ensure_ascii=False)
    var_name = "AF_PRESETS" if global_name == "AFPresets" else "DATA"
    content = (
        f"/* {header_comment}\n"
        f" * Generated by scripts/build_web_bundle.py — do not hand-edit.\n"
        f" */\n"
        f"(function (global) {{\n"
        f"  'use strict';\n"
        f"  var {var_name} = {body};\n"
        f"  var prev = (global.{global_name} && typeof global.{global_name} === 'object') ? global.{global_name} : {{}};\n"
        f"  global.{global_name} = Object.assign({{}}, prev, {var_name});\n"
        f"  if (typeof module !== 'undefined' && module.exports) module.exports = {var_name};\n"
        f"}})(typeof window !== 'undefined' ? window : globalThis);\n"
    )
    out_path.write_text(content, encoding="utf-8")


def publish_web_bundle(
    library_dir: Path,
    miniapp_dir: Path,
    *,
    morph_packs_dir: Path | None = None,
) -> dict:
    """Generate presets.js, library_bundle.js, and optional morph-pack GLBs."""
    presets_payload = build_presets_payload(library_dir)
    bundle_payload, morph_manifest = build_library_bundle_payload(
        library_dir,
        morph_packs_dir=morph_packs_dir,
    )
    miniapp_dir.mkdir(parents=True, exist_ok=True)
    write_js_iife(
        miniapp_dir / "presets.js",
        "Canonical Core presets (all 15 presets) as offline AF1- share codes.",
        "AFPresets",
        presets_payload,
    )
    write_js_iife(
        miniapp_dir / "library_bundle.js",
        "Offline Core library bundle: 110 sliders, 8 couplings, fur profiles, morph packs.",
        "AFLibraryBundle",
        bundle_payload,
    )
    return {
        "presets": len(presets_payload["presets"]),
        "sliders": bundle_payload["counts"]["sliders"],
        "couplings": bundle_payload["counts"]["couplings"],
        "fur_profiles": bundle_payload["counts"]["fur_profiles"],
        "morph_packs": morph_manifest,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build offline AnthroForge web bundles.")
    parser.add_argument(
        "--library",
        type=Path,
        default=APP_DIR / "library",
        help="Path to anthroforge-app/library",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=APP_DIR / "telegram-miniapp",
        help="Output directory for presets.js and library_bundle.js",
    )
    parser.add_argument(
        "--emit-morph-packs",
        type=Path,
        default=None,
        help="Optional directory to emit float32 LIN/SAG morph-pack GLBs",
    )
    args = parser.parse_args(argv)
    summary = publish_web_bundle(
        args.library,
        args.out_dir,
        morph_packs_dir=args.emit_morph_packs,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
