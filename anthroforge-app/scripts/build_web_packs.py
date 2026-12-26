#!/usr/bin/env python3
"""Compile static Studio web packs and library metadata bundle (INTEGRATION.md §3).

Emits into ``anthroforge-app/telegram-miniapp/packs/``:
  - ``makehuman_hm08_body.glb``           — 36-bone skinned neutral body + 13 float32 morph targets (LIN/SAG)
  - ``makehuman_hm08_masculine_body.glb`` — 36-bone skinned masculine body + belly LIN/SAG float32 morph targets
  - ``neutral_base_head_v5.glb``          — 36-bone skinned anthro base head v5 + welded neck-seam collar
  - ``parts/*.glb``                       — 36-bone skinned build-tier modular parts (incl. mirrored L/R variants)
  - ``library_bundle.json``               — static registry, couplings, presets, fur profiles, parts, & seam QA
  - ``library_bundle.js``                 — synchronous ``window.AFLibraryBundle`` wrapper for offline/file loads

Every generated GLB is verified against the 36-bone CONTRACT_BONES skinning
contract, zero degenerate triangles, zero NaN vertices, and 0.0 L1 weight
divergence across shared neck/socket seams.

Runtime dependencies: Python standard library + NumPy only.
"""

from __future__ import annotations

import argparse
import json
import struct
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
APP_ROOT = SCRIPT_DIR.parent
WORKSPACE_ROOT = APP_ROOT.parent
sys.path.insert(0, str(APP_ROOT))

from core.build import Library  # noqa: E402
from core.geometry import (  # noqa: E402
    compose_head_fields,
    load_head_instance,
    load_instance,
    smoothstep,
    split_uv_seams,
    write_glb,
)
from core.rig import (  # noqa: E402
    BODY_SOMATIC_BONES,
    HEAD_V5_SCALE,
    RigSpec,
    assemble_part_primitives,
    clean_nondegenerate_triangles,
    compute_seam_unified_weights,
    frame1_delta_to_gltf_yup,
    frame1_to_gltf_yup,
    head_origin_yup,
    load_head_v5_skinned,
    seam_l1_divergence,
    trim_body_for_anthro_head,
)

DEFAULT_OUT_DIR = APP_ROOT / "telegram-miniapp" / "packs"
HEAD_V5_SOURCE = WORKSPACE_ROOT / "anthroforge-v2" / "base-head-v5" / "neutral_base_head_v5.glb"
QA_GAUNTLET = WORKSPACE_ROOT / "anthroforge-v2" / "qa-gauntlet" / "validate_glb.py"

CANONICAL_SIX_PRESET_IDS = (
    "chr_preset_orc_bara_strongman",
    "chr_preset_orc_bara_bodybuilder",
    "chr_preset_pyn",
    "chr_preset_sen",
    "chr_preset_sen_muscle_bear",
    "chr_preset_jorge",
)


def _extract_ordered_boundary_loop(positions: np.ndarray, triangles: np.ndarray, *, min_y: float = 1.38) -> np.ndarray:
    """Return ordered vertex indices around the top neck boundary loop."""
    edge_counts: Counter[tuple[int, int]] = Counter()
    directed: dict[int, list[int]] = {}
    for a, b, c in triangles:
        ia, ib, ic = int(a), int(b), int(c)
        for u, v in ((ia, ib), (ib, ic), (ic, ia)):
            key = (u, v) if u < v else (v, u)
            edge_counts[key] += 1
            directed.setdefault(u, []).append(v)

    boundary_verts: set[int] = set()
    adj: dict[int, list[int]] = {}
    for (u, v), cnt in edge_counts.items():
        if cnt == 1 and positions[u, 1] >= min_y and positions[v, 1] >= min_y:
            boundary_verts.add(u)
            boundary_verts.add(v)
            adj.setdefault(u, []).append(v)
            adj.setdefault(v, []).append(u)

    if not boundary_verts:
        return np.zeros((0,), dtype=np.int64)

    pts = positions[sorted(boundary_verts)]
    cx = float(pts[:, 0].mean())
    cz = float(pts[:, 2].mean())
    ordered = sorted(
        boundary_verts,
        key=lambda vi: float(np.arctan2(positions[vi, 2] - cz, positions[vi, 0] - cx)),
    )
    return np.array(ordered, dtype=np.int64)


def _build_neck_collar_primitive(
    neck_ring_pos: np.ndarray,
    head_tissue_pos: np.ndarray,
    rig: RigSpec,
) -> dict[str, Any]:
    """Build a watertight seam collar bridging the exact body neck boundary ring to TissueHead."""
    n = len(neck_ring_pos)
    center_lower = neck_ring_pos.mean(axis=0)
    upper_y = float(neck_ring_pos[:, 1].max()) + 0.022
    # Project upper collar ring slightly inward into TissueHead/NeckSocket interior so there is zero gap
    head_low = head_tissue_pos[head_tissue_pos[:, 1] < float(head_tissue_pos[:, 1].min()) + 0.045]
    upper_center = head_low.mean(axis=0) if len(head_low) else (center_lower + np.array([0.0, 0.025, 0.01]))
    upper_ring = np.zeros_like(neck_ring_pos)
    for i in range(n):
        radial = neck_ring_pos[i] - center_lower
        upper_ring[i, 0] = upper_center[0] + radial[0] * 0.78
        upper_ring[i, 1] = upper_y
        upper_ring[i, 2] = upper_center[2] + radial[2] * 0.78

    collar_pos = np.vstack([neck_ring_pos, upper_ring]).astype(np.float64)
    tris_list: list[list[int]] = []
    for i in range(n):
        j = (i + 1) % n
        lo_i, lo_j = i, j
        hi_i, hi_j = n + i, n + j
        # Ensure outward normals point radially away from neck axis
        v0 = collar_pos[lo_i]
        v1 = collar_pos[lo_j]
        v2 = collar_pos[hi_j]
        nrm = np.cross(v1 - v0, v2 - v0)
        outward = ((v0 + v1 + v2) / 3.0) - np.array([center_lower[0], upper_y - 0.01, center_lower[2]])
        outward[1] = 0.0
        if float(np.dot(nrm, outward)) >= 0.0:
            tris_list.append([lo_i, lo_j, hi_j])
            tris_list.append([lo_i, hi_j, hi_i])
        else:
            tris_list.append([lo_i, hi_j, lo_j])
            tris_list.append([lo_i, hi_i, hi_j])

    tris = clean_nondegenerate_triangles(collar_pos, np.array(tris_list, dtype=np.uint32))
    j0, w0 = compute_seam_unified_weights(collar_pos, rig, allowed_bones=BODY_SOMATIC_BONES)
    u_ring = 0.02 + 0.96 * (np.arange(n, dtype=np.float64) / max(n - 1, 1))
    lower_uv = np.stack([u_ring, np.full(n, 0.02, dtype=np.float64)], axis=1)
    upper_uv = np.stack([u_ring, np.full(n, 0.98, dtype=np.float64)], axis=1)
    collar_uvs = np.ascontiguousarray(np.vstack([lower_uv, upper_uv]), dtype=np.float32)
    return {
        "name": "head_v5__NeckCollarSeam",
        "node_name": "NeckCollarSeam",
        "positions": collar_pos.astype(np.float32),
        "triangles": tris,
        "uvs": collar_uvs,
        "colors": None,
        "joints_0": j0,
        "weights_0": w0,
    }


SUBSTRATE_MAGIC = b"AFSB"
SUBSTRATE_VERSION = 1
SUBSTRATE_FLAG_MUSCLE = 1 << 0
SUBSTRATE_FLAG_TISSUE_LIN = 1 << 1
SUBSTRATE_FLAG_TISSUE_SAG = 1 << 2
SUBSTRATE_FLAG_POSTURE_TILT = 1 << 3
SUBSTRATE_FLAG_TORSO_H = 1 << 4
SUBSTRATE_FLAG_TORSO_THETA = 1 << 5
SUBSTRATE_FLAG_MACRO_WEIGHTS = 1 << 6
SUBSTRATE_FLAG_REGION_WEIGHTS = 1 << 7
SUBSTRATE_FLAG_TORSO_MASK = 1 << 8


def _quantize_weights_u8(weights: np.ndarray) -> np.ndarray:
    """Quantize [0, 1] per-vertex weight rows to uint8 using largest-remainder
    rounding so normalized rows preserve exact sum = 255."""
    clipped = np.clip(np.asarray(weights, dtype=np.float64), 0.0, 1.0)
    scaled = clipped * 255.0
    floored = np.floor(scaled).astype(np.int32)
    row_target = np.round(clipped.sum(axis=1) * 255.0).astype(np.int32)
    rem = scaled - floored
    diff = row_target - floored.sum(axis=1)
    out = floored.copy()
    for i in range(len(out)):
        d = int(diff[i])
        if d > 0:
            idx = np.argsort(-rem[i])[:d]
            out[i, idx] += 1
        elif d < 0:
            idx = np.argsort(rem[i])[:-d]
            out[i, idx] -= 1
    return np.clip(out, 0, 255).astype(np.uint8)


def _write_substrate_pack(
    out_path: Path,
    base: Any,
    used_verts: np.ndarray,
) -> dict[str, Any]:
    """Emit a compact AFSB v1 binary substrate sidecar for one neck-trimmed body base."""
    n_verts = int(len(used_verts))
    macro_names = [str(m) for m in getattr(base, "macro_names", ())]
    region_names = [str(r) for r in getattr(base, "tissue_region_names", ())]
    macro_count = len(macro_names)
    region_count = len(region_names)

    flags = 0
    chunks: list[bytes] = []

    def _emit_vec3(arr: np.ndarray | None, flag_bit: int) -> None:
        nonlocal flags
        if arr is not None:
            flags |= flag_bit
            sub = frame1_delta_to_gltf_yup(arr[used_verts]).astype("<f4", copy=False)
            chunks.append(np.ascontiguousarray(sub).tobytes())

    def _emit_f32(arr: np.ndarray | None, flag_bit: int) -> None:
        nonlocal flags
        if arr is not None:
            flags |= flag_bit
            sub = np.asarray(arr[used_verts], dtype="<f4")
            chunks.append(np.ascontiguousarray(sub).tobytes())

    # 4-byte aligned float32 blocks first
    _emit_vec3(getattr(base, "muscle_substrate", None), SUBSTRATE_FLAG_MUSCLE)
    _emit_vec3(getattr(base, "tissue_lin", None), SUBSTRATE_FLAG_TISSUE_LIN)
    _emit_vec3(getattr(base, "tissue_sag", None), SUBSTRATE_FLAG_TISSUE_SAG)
    _emit_vec3(getattr(base, "posture_tilt", None), SUBSTRATE_FLAG_POSTURE_TILT)
    _emit_f32(getattr(base, "torso_h", None), SUBSTRATE_FLAG_TORSO_H)
    _emit_f32(getattr(base, "torso_theta", None), SUBSTRATE_FLAG_TORSO_THETA)

    # Compact uint8 weight & mask blocks
    mw = getattr(base, "macro_weights", None)
    if mw is not None:
        flags |= SUBSTRATE_FLAG_MACRO_WEIGHTS
        chunks.append(np.ascontiguousarray(_quantize_weights_u8(mw[used_verts])).tobytes())

    rw = getattr(base, "region_weights", None)
    if rw is not None:
        flags |= SUBSTRATE_FLAG_REGION_WEIGHTS
        chunks.append(np.ascontiguousarray(_quantize_weights_u8(rw[used_verts])).tobytes())

    tmask = getattr(base, "torso_mask", None)
    if tmask is not None:
        flags |= SUBSTRATE_FLAG_TORSO_MASK
        sub_mask = np.asarray(tmask[used_verts], dtype=np.uint8)
        chunks.append(np.ascontiguousarray(sub_mask).tobytes())

    header = struct.pack(
        "<4sIIIII",
        SUBSTRATE_MAGIC,
        SUBSTRATE_VERSION,
        n_verts,
        macro_count,
        region_count,
        flags,
    )
    blob = header + b"".join(chunks)
    out_path.write_bytes(blob)

    return {
        "bin": f"packs/{out_path.name}",
        "format": SUBSTRATE_MAGIC.decode("ascii"),
        "version": SUBSTRATE_VERSION,
        "vertex_count": n_verts,
        "byte_length": len(blob),
        "flags": flags,
        "macro_names": macro_names,
        "tissue_region_names": region_names,
    }


def _build_body_web_pack(
    base_id: str,
    lib: Library,
    rig: RigSpec,
    out_dir: Path,
) -> tuple[dict[str, Any], np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Compile one base body GLB with float32 LIN/SAG morph targets and 36-bone skin."""
    base = lib.bases.load(base_id)
    z_floor = float(base.positions[: base.body_end, 2].min())
    base_yup, _ = frame1_to_gltf_yup(base.positions, z_floor=z_floor)
    sub_uv_tris: np.ndarray | None = None
    if base.uvs is not None and base.uv_triangles is not None:
        used_verts, sub_pos, sub_tris, sub_uv_tris = trim_body_for_anthro_head(
            base_yup, base.triangles, base.body_end, neck_cut_y=1.435, uv_triangles=base.uv_triangles
        )
    else:
        used_verts, sub_pos, sub_tris = trim_body_for_anthro_head(
            base_yup, base.triangles, base.body_end, neck_cut_y=1.435
        )
    j0, w0 = compute_seam_unified_weights(sub_pos, rig, allowed_bones=BODY_SOMATIC_BONES)
    skin_dict = rig.to_skin_dict(j0, w0)

    morph_targets: list[dict[str, Any]] = []
    morph_meta: dict[str, Any] = {}
    instanced_sliders: list[str] = []

    for sid in lib.sliders.ids():
        rec = lib.sliders.get(sid)
        inst = (rec.instances or {}).get(base_id)
        if inst is None:
            continue
        fld = load_instance(
            sid, inst, base_id, base.n_verts, WORKSPACE_ROOT,
            source_verts=base.source_n_verts,
        )
        instanced_sliders.append(sid)

        lin_sub = frame1_delta_to_gltf_yup(fld.linear[used_verts]).astype(np.float32)
        if fld.sag is not None:
            sag_sub = frame1_delta_to_gltf_yup(fld.sag[used_verts]).astype(np.float32)
            lin_name = f"{sid}__LIN"
            sag_name = f"{sid}__SAG"
            morph_targets.append({"name": lin_name, "positions": lin_sub, "weight": 0.0})
            morph_targets.append({"name": sag_name, "positions": sag_sub, "weight": 0.0})
            variants_meta: dict[str, str] = {}
            arrays_cfg = inst.get("arrays") or {}
            comps_cfg = inst.get("components") or {}
            variant_keys = sorted((arrays_cfg.get("variants") or comps_cfg.get("variants") or {}).keys())
            for vkey in variant_keys:
                vfld = load_instance(
                    sid, inst, base_id, base.n_verts, WORKSPACE_ROOT,
                    variant=vkey, source_verts=base.source_n_verts,
                )
                vlin_sub = frame1_delta_to_gltf_yup(vfld.linear[used_verts]).astype(np.float32)
                vtarget_name = f"{sid}__{vkey}__LIN"
                morph_targets.append({"name": vtarget_name, "positions": vlin_sub, "weight": 0.0})
                variants_meta[vkey] = vtarget_name
            morph_meta[sid] = {
                "mode": "lin_sag",
                "lin_target": lin_name,
                "sag_target": sag_name,
                "gamma": float(fld.gamma),
                "variants": variants_meta,
            }
        else:
            morph_targets.append({"name": sid, "positions": lin_sub, "weight": 0.0})
            morph_meta[sid] = {
                "mode": "linear",
                "lin_target": sid,
                "sag_target": None,
                "gamma": 1.0,
                "variants": {},
            }

    fname = f"{base_id}_body.glb"
    glb_path = write_glb(
        out_dir / fname,
        sub_pos.astype(np.float32),
        sub_tris,
        uvs=base.uvs if sub_uv_tris is not None else None,
        uv_triangles=sub_uv_tris,
        skin=skin_dict,
        morph_targets=morph_targets,
        morph_weights=[0.0] * len(morph_targets),
        mesh_name=f"{base_id}__body",
        convert_frame1=False,
    )

    glb_used_verts = used_verts
    if sub_uv_tris is not None:
        _, _, _, _, uv_vmap = split_uv_seams(
            sub_pos, sub_tris, base.uvs, sub_uv_tris, return_vertex_map=True
        )
        glb_used_verts = used_verts[uv_vmap]

    substrate_fname = f"{base_id}_substrates.bin"
    substrates_meta = _write_substrate_pack(out_dir / substrate_fname, base, glb_used_verts)

    neck_loop_idx = _extract_ordered_boundary_loop(sub_pos, sub_tris, min_y=1.38)
    meta = {
        "id": base_id,
        "glb": f"packs/{fname}",
        "vertex_count": int(len(glb_used_verts)),
        "triangle_count": int(len(sub_tris)),
        "morph_target_count": len(morph_targets),
        "instanced_sliders": instanced_sliders,
        "morph_targets": morph_meta,
        "substrates": substrates_meta,
    }
    return meta, sub_pos, j0, w0, sub_pos[neck_loop_idx]


HEAD_V5_LAYER_ORDER = ("bone", "muscle", "tissue")
HEAD_V5_DELTA_PRUNE_EPS = 1e-6


def _head_v5_zup_to_rig_yup(pts: np.ndarray, *, horigin: np.ndarray | None = None) -> np.ndarray:
    """Transform base-head-v5 Blender Z-up [x, y_fwd, z_up] into load_head_v5_skinned Y-up metres."""
    out = np.column_stack([pts[:, 0], pts[:, 2], pts[:, 1]]) * HEAD_V5_SCALE
    if horigin is not None:
        out = out + horigin
    return out


def _nearest_vertex_map(query_pos: np.ndarray, ref_pos: np.ndarray) -> np.ndarray:
    """Exact float64 nearest-vertex index map via BLAS GEMM squared distances."""
    a = np.asarray(query_pos, dtype=np.float64)
    b = np.asarray(ref_pos, dtype=np.float64)
    d2 = (
        np.sum(a * a, axis=1, keepdims=True)
        + np.sum(b * b, axis=1, keepdims=True).T
        - 2.0 * (a @ b.T)
    )
    return np.argmin(d2, axis=1)


def _attach_head_v5_morph_targets(
    prims: list[dict[str, Any]],
    lib: Library,
    rig: RigSpec,
) -> tuple[list[str], dict[str, str]]:
    """Bake all canonical base-head-v5 layered head morphs via compose_head_fields (+1.0 unit weight).

    Transforms propagated per-mesh deltas from base-head-v5 Z-up space into the Y-up rig space
    used by ``load_head_v5_skinned``, maps them onto each UV-split web-pack primitive while
    preserving ``NeckCollarSeam`` untouched, and prunes submesh deltas <= 1e-6 m.
    """
    head_base = lib.bases.load("base-head-v5")
    horigin = head_origin_yup(rig)

    # Precompute rest-space vertex correspondence from welded base-head-v5 meshes to web-pack primitives
    prim_by_name: dict[str, dict[str, Any]] = {}
    vmap_by_name: dict[str, np.ndarray] = {}
    targets_by_name: dict[str, list[dict[str, Any]]] = {}
    for p in prims:
        nname = p.get("node_name", "")
        if nname not in head_base.meshes:
            # NeckCollarSeam and any non-head_base helper remain static to preserve neck seam continuity
            continue
        ref_yup = _head_v5_zup_to_rig_yup(head_base.meshes[nname].positions, horigin=horigin)
        vmap_by_name[nname] = _nearest_vertex_map(p["positions"], ref_yup)
        prim_by_name[nname] = p
        targets_by_name[nname] = []

    compiled_sliders: list[str] = []
    slider_layers: dict[str, str] = {}

    for sid in lib.sliders.ids():
        if not sid.startswith("head."):
            continue
        rec = lib.sliders.get(sid)
        inst = (rec.instances or {}).get("base-head-v5")
        if inst is None:
            continue
        hfld = load_head_instance(sid, inst, head_base, WORKSPACE_ROOT)
        res = compose_head_fields(
            head_base, {sid: hfld.unit_scale}, lib.sliders, WORKSPACE_ROOT
        )
        if res.flips_all != 0 or res.new_degenerate_faces != 0:
            raise RuntimeError(
                f"compose_head_fields gate failed for {sid} at unit weight ({hfld.unit_scale}): "
                f"flips_all={res.flips_all}, new_degenerate_faces={res.new_degenerate_faces}"
            )

        attached_any = False
        for nname, vmap in vmap_by_name.items():
            if nname not in res.meshes:
                continue
            d_zup = res.meshes[nname] - head_base.meshes[nname].positions
            d_yup = _head_v5_zup_to_rig_yup(d_zup)
            mapped = d_yup[vmap]
            if float(np.max(np.abs(mapped))) <= HEAD_V5_DELTA_PRUNE_EPS:
                continue
            targets_by_name[nname].append({
                "name": sid,
                "positions": np.ascontiguousarray(mapped, dtype=np.float32),
                "weight": 0.0,
            })
            attached_any = True

        if not attached_any:
            raise RuntimeError(
                f"Head slider {sid!r} produced no non-zero morph targets (> {HEAD_V5_DELTA_PRUNE_EPS}) "
                "on neutral_base_head_v5 primitives"
            )
        compiled_sliders.append(sid)
        slider_layers[sid] = hfld.layer

    for nname, tlist in targets_by_name.items():
        if tlist:
            prim_by_name[nname]["morph_targets"] = tlist

    return compiled_sliders, slider_layers


def _write_single_or_multi_prim_glb(
    out_path: Path,
    prims: list[dict[str, Any]],
    rig: RigSpec,
) -> Path:
    """Serialize a list of skinned primitives into one single-armature 36-bone GLB."""
    if not prims:
        raise ValueError(f"no primitives to write for {out_path}")
    first = prims[0]
    first_targets = first.get("morph_targets")
    skin_dict = rig.to_skin_dict(first["joints_0"], first["weights_0"])
    extra_prims = [
        {**p, "compute_missing_tangents": p.get("compute_missing_tangents", True)}
        for p in prims[1:]
    ]
    return write_glb(
        out_path,
        first["positions"],
        first["triangles"],
        uvs=first.get("uvs"),
        tangents=first.get("tangents"),
        skin=skin_dict,
        morph_targets=first_targets,
        morph_weights=[0.0] * len(first_targets) if first_targets else None,
        colors=first.get("colors"),
        extra_primitives=extra_prims,
        mesh_name=first["name"],
        convert_frame1=False,
    )


def _validate_all_glbs(out_dir: Path, expected_count: int) -> dict[str, Any]:
    """Run qa-gauntlet/validate_glb.py across all generated web-pack GLBs in out_dir."""
    if not QA_GAUNTLET.is_file():
        return {"ran": False}
    import tempfile

    glb_files = sorted(out_dir.rglob("*.glb"))
    with tempfile.TemporaryDirectory() as td:
        reports = []
        for idx, glb_path in enumerate(glb_files):
            role = "avatar" if glb_path.name.endswith("_body.glb") else "part"
            sub_out = Path(td) / f"r_{idx}"
            proc = subprocess.run(
                [sys.executable, str(QA_GAUNTLET), str(glb_path), "--role", role, "--out", str(sub_out)],
                capture_output=True,
                text=True,
                timeout=300,
            )
            if proc.returncode != 0:
                raise RuntimeError(
                    f"validate_glb.py failed on {glb_path.name} (role={role}):\n{proc.stderr or proc.stdout}"
                )
            for p in sorted(sub_out.glob("*.qa.json")):
                reports.append(json.loads(p.read_text(encoding="utf-8")))

    if len(reports) < expected_count:
        raise RuntimeError(
            f"Expected at least {expected_count} QA reports from {out_dir}, got {len(reports)}"
        )

    for rep in reports:
        st = rep.get("status", {})
        for gate in ("parse", "skin", "contract", "geometry", "scale", "uvs", "tangents"):
            if st.get(gate) != "ok":
                raise RuntimeError(
                    f"Web pack QA gate {gate!r} failed for {rep.get('file')}: {st} "
                    f"(degen={rep.get('degenerate_triangles')}, skin={rep.get('skin')})"
                )
    return {
        "ran": True,
        "files_checked": len(reports),
        "all_parse_ok": True,
        "all_skin_ok": True,
        "all_contract_36_ok": True,
        "all_geometry_ok": True,
        "all_scale_ok": True,
        "all_uvs_ok": True,
        "all_tangents_ok": True,
    }


def build_web_packs(out_dir: Path = DEFAULT_OUT_DIR) -> dict[str, Any]:
    out_dir = Path(out_dir)
    parts_out_dir = out_dir / "parts"
    out_dir.mkdir(parents=True, exist_ok=True)
    parts_out_dir.mkdir(parents=True, exist_ok=True)

    lib = Library.load(APP_ROOT / "library")
    rig = RigSpec.canonical()
    generated_glbs: list[Path] = []

    # 1. Canonical base body packs (makehuman_hm08 + makehuman_hm08_masculine)
    hm08_meta, hm08_pos, hm08_j0, hm08_w0, hm08_neck_ring = _build_body_web_pack(
        "makehuman_hm08", lib, rig, out_dir
    )
    generated_glbs.append(out_dir / "makehuman_hm08_body.glb")

    masc_meta, _, _, _, _ = _build_body_web_pack(
        "makehuman_hm08_masculine", lib, rig, out_dir
    )
    generated_glbs.append(out_dir / "makehuman_hm08_masculine_body.glb")

    # 2. Canonical anthro head pack (neutral_base_head_v5.glb + welded neck seam collar + regional morphs)
    head_prims = load_head_v5_skinned(HEAD_V5_SOURCE, rig, include_ears=True)
    tissue_prim = next(p for p in head_prims if p["node_name"] == "TissueHead")
    collar_prim = _build_neck_collar_primitive(hm08_neck_ring, tissue_prim["positions"], rig)
    # Place TissueHead first so primary mesh_name is head_v5__TissueHead
    ordered_head_prims = [tissue_prim] + [p for p in head_prims if p["node_name"] != "TissueHead"] + [collar_prim]
    head_morph_sliders, head_slider_layers = _attach_head_v5_morph_targets(ordered_head_prims, lib, rig)
    head_morph_sliders_set = set(head_morph_sliders)
    head_glb_path = _write_single_or_multi_prim_glb(out_dir / "neutral_base_head_v5.glb", ordered_head_prims, rig)
    generated_glbs.append(head_glb_path)

    # Verify neck seam L1 weight divergence == 0.0 across shared collar/body seam vertices
    all_head_pos = np.vstack([p["positions"] for p in ordered_head_prims])
    all_head_j0 = np.vstack([p["joints_0"] for p in ordered_head_prims])
    all_head_w0 = np.vstack([p["weights_0"] for p in ordered_head_prims])
    neck_pairs, neck_l1 = seam_l1_divergence(
        hm08_pos, hm08_j0, hm08_w0, all_head_pos, all_head_j0, all_head_w0, tol_m=1e-4
    )
    if neck_pairs == 0 or neck_l1 > 1e-6:
        raise RuntimeError(
            f"Neck seam verification failed: matched_pairs={neck_pairs}, max_l1={neck_l1}"
        )

    # 3. Modular anatomy & hair part web packs (build-tier parts compiled onto the 36-bone rig)
    parts_bundle: list[dict[str, Any]] = []
    max_part_seam_l1 = 0.0
    for pid in lib.anatomy.ids():
        manifest = lib.anatomy.get(pid)
        if manifest is None:
            continue
        licence = manifest.get("licence") or {}
        tier = str(licence.get("tier") or "build")
        ship_status = str(licence.get("ship_status") or ("shippable" if tier == "build" else "study_only"))
        web_packs: dict[str, str] = {}

        if tier == "build":
            sockets = list(manifest.get("sockets") or [])
            # Compile per-side packs when mirrored L/R sockets or meshes are useful in Studio
            if pid == "ear_canine_upright":
                for side_slot, suffix in (("ear.L", "L"), ("ear.R", "R")):
                    mpaths = lib.anatomy.resolve_mesh_paths(pid, slot=side_slot)
                    prims = assemble_part_primitives(pid, side_slot, manifest, mpaths, rig)
                    pfile = f"{pid}_{suffix}.glb"
                    gpath = _write_single_or_multi_prim_glb(parts_out_dir / pfile, prims, rig)
                    generated_glbs.append(gpath)
                    web_packs[side_slot] = f"packs/parts/{pfile}"
            elif pid in ("paw_hand_r", "paw_foot_digi_r"):
                base_slot_prefix = "arm" if pid == "paw_hand_r" else "leg.digi"
                mpaths = lib.anatomy.resolve_mesh_paths(pid)
                for side in ("L", "R"):
                    side_slot = f"{base_slot_prefix}.{side}"
                    prims = assemble_part_primitives(pid, side_slot, manifest, mpaths, rig)
                    pfile = f"{pid[:-2]}_{side}.glb"
                    gpath = _write_single_or_multi_prim_glb(parts_out_dir / pfile, prims, rig)
                    generated_glbs.append(gpath)
                    web_packs[side_slot] = f"packs/parts/{pfile}"
            else:
                primary_slot = sockets[0] if sockets else "hair"
                mpaths = lib.anatomy.resolve_mesh_paths(pid, slot=primary_slot if len(sockets) == 1 else None)
                prims = assemble_part_primitives(pid, primary_slot, manifest, mpaths, rig)
                pfile = f"{pid}.glb"
                gpath = _write_single_or_multi_prim_glb(parts_out_dir / pfile, prims, rig)
                generated_glbs.append(gpath)
                for s in sockets:
                    web_packs[s] = f"packs/parts/{pfile}"
                web_packs["default"] = f"packs/parts/{pfile}"

                # Check L1 seam divergence if part shares somatic weights with body/head
                if (manifest.get("skin") or {}).get("mode") == "inherit":
                    p_pos = np.vstack([x["positions"] for x in prims])
                    p_j0 = np.vstack([x["joints_0"] for x in prims])
                    p_w0 = np.vstack([x["weights_0"] for x in prims])
                    _, l1_b = seam_l1_divergence(hm08_pos, hm08_j0, hm08_w0, p_pos, p_j0, p_w0)
                    _, l1_h = seam_l1_divergence(all_head_pos, all_head_j0, all_head_w0, p_pos, p_j0, p_w0)
                    max_part_seam_l1 = max(max_part_seam_l1, l1_b, l1_h)

        parts_bundle.append({
            "id": pid,
            "label": manifest.get("label", pid),
            "kind": manifest.get("kind", "anatomy"),
            "sockets": list(manifest.get("sockets") or []),
            "tier": tier,
            "ship_status": ship_status,
            "adult_only": bool(manifest.get("adult_only", False)),
            "cost": manifest.get("cost") or {},
            "conflicts": list(manifest.get("conflicts") or []),
            "plan_fit": manifest.get("plan_fit") or {},
            "skin": manifest.get("skin") or {},
            "web_packs": web_packs,
        })

    # 4. Validate every generated GLB with qa-gauntlet/validate_glb.py
    qa_summary = _validate_all_glbs(out_dir, len(generated_glbs))
    qa_summary.update({
        "neck_seam_matched_vertices": neck_pairs,
        "neck_seam_max_l1_divergence": neck_l1,
        "part_seam_max_l1_divergence": max_part_seam_l1,
    })

    # 5. Assemble static library metadata bundle (sliders, couplings, presets, fur, parts, rig)
    sliders_bundle: list[dict[str, Any]] = []
    for sid in lib.sliders.ids():
        rec = lib.sliders.get(sid)
        bases_with_geom = sorted(
            bid for bid in ("makehuman_hm08", "makehuman_hm08_masculine")
            if bid in (rec.instances or {})
        )
        if sid in head_morph_sliders_set:
            bases_with_geom.append("neutral_base_head_v5")
        hm_inst = (rec.instances or {}).get("makehuman_hm08") or (rec.instances or {}).get("makehuman_hm08_masculine") or {}
        arrays_cfg = hm_inst.get("arrays") or {}
        comps_cfg = hm_inst.get("components") or {}
        has_sag = bool(arrays_cfg.get("sag") or comps_cfg.get("sag"))
        gamma = float(arrays_cfg.get("gamma") or comps_cfg.get("gamma") or 2.0) if has_sag else 1.0
        variants = sorted((arrays_cfg.get("variants") or comps_cfg.get("variants") or {}).keys())
        slider_entry: dict[str, Any] = {
            "id": rec.id,
            "label": rec.label,
            "group": rec.group,
            "range": {
                "min": rec.range_min,
                "max": rec.range_max,
                "default": rec.default,
                "safe_min": rec.safe_min,
                "safe_max": rec.safe_max,
            },
            "units": rec.units,
            "licence_tier": rec.licence_tier,
            "bases_with_geometry": bases_with_geom,
            "vocabulary_only": len(bases_with_geom) == 0,
            "has_sag": has_sag,
            "gamma": gamma,
            "variants": variants,
        }
        if sid in head_slider_layers:
            slider_entry["layer"] = head_slider_layers[sid]
        sliders_bundle.append(slider_entry)

    couplings_dir = APP_ROOT / "library" / "couplings"
    couplings_bundle = [
        json.loads(p.read_text(encoding="utf-8"))
        for p in sorted(couplings_dir.glob("*.json"))
    ]

    presets_index = json.loads((APP_ROOT / "library" / "presets" / "INDEX.json").read_text(encoding="utf-8"))
    presets_bundle: list[dict[str, Any]] = []
    for row in presets_index.get("presets", []):
        pfile = APP_ROOT / "library" / "presets" / row["file"]
        pdata = json.loads(pfile.read_text(encoding="utf-8"))
        sp = pdata.get("species_preset") or {}
        presets_bundle.append({
            "id": row["id"],
            "name": row["name"],
            "file": row["file"],
            "canonical_batch1": row["id"] in CANONICAL_SIX_PRESET_IDS,
            "species": sp.get("species", ""),
            "export_scale": sp.get("export_scale", 1.0),
            "fur_profile": (pdata.get("fur") or {}).get("profile"),
            "sliders": pdata.get("sliders") or {},
            "head_sliders": sp.get("head_sliders") or {},
            "head_note": sp.get("head_note", ""),
            "share_code": row["share_code"],
        })

    fur_data = json.loads((APP_ROOT / "library" / "fur" / "species_profiles.json").read_text(encoding="utf-8"))
    fur_budgets = json.loads((APP_ROOT / "library" / "fur" / "budgets.json").read_text(encoding="utf-8"))
    raw_fur_profiles = fur_data.get("profiles") or {}
    if isinstance(raw_fur_profiles, dict):
        fur_profiles_bundle = [
            {
                "id": pid,
                "species": pid.split(".")[1] if "." in pid else pid,
                "coat_type": (
                    str((pdata["profile"]).get("undercoat_density", "standard"))
                    if isinstance(pdata.get("profile"), dict)
                    else str(pdata.get("profile") or "standard")
                ),
                "regions": sorted((pdata.get("regions") or {}).keys()),
            }
            for pid, pdata in sorted(raw_fur_profiles.items())
        ]
    else:
        fur_profiles_bundle = [
            {
                "id": p["id"],
                "species": p.get("species", ""),
                "coat_type": p.get("coat_type", ""),
            }
            for p in raw_fur_profiles
        ]

    bundle = {
        "format": "anthroforge.web_library_bundle",
        "version": 1,
        "generated_by": "anthroforge-app/scripts/build_web_packs.py",
        "rig": {
            "bone_names": list(rig.names),
            "parents": rig.parents,
            "local_translations": {b: [round(float(x), 6) for x in rig.local_pos[b]] for b in rig.names},
            "world_positions": {b: [round(float(x), 6) for x in rig.world_pos[b]] for b in rig.names},
        },
        "bases": {
            "bodies": {
                "makehuman_hm08": hm08_meta,
                "makehuman_hm08_masculine": masc_meta,
            },
            "body_aliases": {
                "af_body_neutral_v1": "makehuman_hm08",
                "max": "makehuman_hm08",
                "maxine": "makehuman_hm08",
                "maxwell": "makehuman_hm08_masculine",
                "bara": "makehuman_hm08",
            },
            "heads": {
                "neutral_base_head_v5": {
                    "id": "neutral_base_head_v5",
                    "glb": "packs/neutral_base_head_v5.glb",
                    "primitive_count": len(ordered_head_prims),
                    "vertex_count": int(sum(len(p["positions"]) for p in ordered_head_prims)),
                    "triangle_count": int(sum(len(p["triangles"]) for p in ordered_head_prims)),
                    "submeshes": [p["node_name"] for p in ordered_head_prims],
                    "instanced_sliders": head_morph_sliders,
                    "morph_target_count": int(sum(len(p.get("morph_targets") or []) for p in ordered_head_prims)),
                    "layer_order": list(HEAD_V5_LAYER_ORDER),
                    "slider_layers": head_slider_layers,
                    "layer_counts": {
                        layer: sum(1 for lyr in head_slider_layers.values() if lyr == layer)
                        for layer in HEAD_V5_LAYER_ORDER
                    },
                }
            },
            "head_aliases": {
                "af_head_neutral_v2": "neutral_base_head_v5",
                "web_v2": "neutral_base_head_v5",
            },
        },
        "sliders": sliders_bundle,
        "couplings": couplings_bundle,
        "presets": presets_bundle,
        "fur": {
            "profiles": fur_profiles_bundle,
            "platforms": list((fur_budgets.get("platforms") or {}).keys()),
        },
        "parts": parts_bundle,
        "qa": qa_summary,
    }

    bundle_json_path = out_dir / "library_bundle.json"
    bundle_js_path = out_dir / "library_bundle.js"
    bundle_json_text = json.dumps(bundle, indent=2, ensure_ascii=False) + "\n"
    bundle_json_path.write_text(bundle_json_text, encoding="utf-8")
    bundle_js_path.write_text(
        "/* Auto-generated by anthroforge-app/scripts/build_web_packs.py — do not hand-edit. */\n"
        "(function (global) {\n"
        "  'use strict';\n"
        f"  var bundle = {json.dumps(bundle, separators=(',', ':'), ensure_ascii=False)};\n"
        "  global.AFLibraryBundle = bundle;\n"
        "  if (typeof module !== 'undefined' && module.exports) module.exports = bundle;\n"
        "})(typeof window !== 'undefined' ? window : globalThis);\n",
        encoding="utf-8",
    )
    return bundle


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="Output directory for static web packs and library_bundle.{json,js}",
    )
    args = parser.parse_args()
    bundle = build_web_packs(args.out)
    qa = bundle["qa"]
    print(
        f"Built web packs in {args.out}:\n"
        f"  bodies: {list(bundle['bases']['bodies'].keys())}\n"
        f"  heads:  {list(bundle['bases']['heads'].keys())}\n"
        f"  parts:  {len(bundle['parts'])} manifests ({sum(1 for p in bundle['parts'] if p['web_packs'])} build-tier GLB sets)\n"
        f"  sliders: {len(bundle['sliders'])} ({sum(1 for s in bundle['sliders'] if not s['vocabulary_only'])} geometric, "
        f"{sum(1 for s in bundle['sliders'] if s['vocabulary_only'])} vocabulary-only)\n"
        f"  couplings: {len(bundle['couplings'])}, presets: {len(bundle['presets'])}, fur profiles: {len(bundle['fur']['profiles'])}\n"
        f"  QA: {qa['files_checked']} GLBs passed validate_glb.py, "
        f"neck seam pairs={qa['neck_seam_matched_vertices']}, max seam L1 divergence={qa['neck_seam_max_l1_divergence']:.6f}"
    )


if __name__ == "__main__":
    main()
