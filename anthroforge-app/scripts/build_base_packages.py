#!/usr/bin/env python3
"""Build AnthroForge body and head base geometry packages under ``library/bases/``.

Outputs:
- ``makehuman_hm08.npz`` & ``makehuman_hm08.json`` (default-macro hm08 body base,
  13,380 body verts with helper islands stripped, smooth per-vertex macro-region
  and 12-region tissue weights, torso parameters, body edges, and staged
  surface-field substrates).
- ``makehuman_hm08_masculine.npz`` & ``makehuman_hm08_masculine.json`` (gender-1.0
  hm08 body base with smooth per-vertex macro/regional weights and re-derived
  staged substrates).
- ``base-head-v5.npz`` & ``base-head-v5.json`` (multi-mesh mammalian species head
  base extracted from ``neutral_base_head_v5.blend``, including forward-calibrated
  ``Skull``, ``Muscles``, and ``SkullMandible`` underlayers, vertex groups, and
  ``af_head_neutral_v2`` alias).
- ``anthroforge-v2/base-head-v5/neutral_base_head_v5.layers.json`` & updated
  ``neutral_base_head_v5.glb`` retaining all three anatomical underlayers.
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
import zipfile
from pathlib import Path

import numpy as np

APP = Path(__file__).resolve().parent.parent
WS = APP.parent
sys.path.insert(0, str(APP))

from core.bases import MACRO_NAMES, REGION_NAMES, BaseRegistry  # noqa: E402
from core.geometry import (  # noqa: E402
    export_head_positions,
    export_positions,
    generate_cylindrical_uvs,
    signed_volume,
)
from core.materials import UV_REGION_NAMES  # noqa: E402
from core.rig import (  # noqa: E402
    CONTRACT_BONES,
    compute_hm08_rig_and_weights,
)
OUT = APP / "library" / "bases"
MPFB_ZIP = WS / "stick-figure-avatar" / "photoreal" / "tools" / "mpfb2.zip"
UV_SOURCE_NPZ = OUT / "mpfb_hm08_uv_source.npz"
FP_WORK = WS / "anthroforge-v2" / "first-proof" / "work"
BARA_WORK = WS / "anthroforge-v2" / "bara-proof" / "work"
MASC = WS / "anthroforge-v2" / "masculine-base"
HEAD_V5_DIR = WS / "anthroforge-v2" / "base-head-v5"
HEAD_V6_DIR = WS / "anthroforge-v2" / "base-head-v6"

BODY_END = 13380
SOURCE_VERTS = 19158
BODY_TRIS = 26756
DM_M = 0.1

HEAD_SURFACE_MESHES = ("TissueHead", "Jaw", "Ear_L", "Ear_R")
HEAD_ANATOMY_MESHES = ("Skull", "Muscles", "SkullMandible")
HEAD_PART_MESHES = (
    "Eyeball_L", "Eyeball_R", "Iris_L", "Iris_R", "Pupil_L", "Pupil_R",
    "Eyelid_L", "Eyelid_R", "LidMargin_L", "LidMargin_R",
    "NoseLeather", "TeethUpper", "TeethLower", "Tongue", "Throat",
    "NeckSocket", "NeckSocketDisc",
)


def verify_body_shell_volume(
    name: str,
    positions: np.ndarray,
    triangles: np.ndarray,
    body_end: int = BODY_END,
) -> float:
    """Verify that the exported closed body shell has positive signed volume."""
    body_tris = triangles[np.all(triangles < body_end, axis=1)]
    vol = signed_volume(export_positions(positions), body_tris)
    print(f"{name}: exported closed body volume = {vol:.6f} m^3")
    if vol <= 0.0:
        raise RuntimeError(
            f"base package {name!r} has non-positive exported body volume ({vol:.6f} m^3) "
            "— base mesh shell is inverted"
        )
    return vol


def verify_existing_packages() -> dict[str, float]:
    reg = BaseRegistry(OUT)
    vols: dict[str, float] = {}
    for bid in reg.ids():
        base = reg.load(bid)
        if base.kind != "body":
            continue
        vols[bid] = verify_body_shell_volume(bid, base.positions, base.triangles, base.body_end)
    return vols


def _parse_obj_lines(lines: list[str]) -> dict[str, np.ndarray]:
    """Parse v, vt, g, and f v/vt from MPFB2 base.obj and symmetrize -X
    polygon UVs onto +X sagittal partners (UV.md §5 U3/U10 shared-texel)."""
    verts: list[list[float]] = []
    uvs: list[list[float]] = []
    quads_v: list[list[int]] = []
    quads_vt: list[list[int]] = []
    quad_groups: list[str] = []
    cur_group = "default"
    for ln in lines:
        if ln.startswith("v "):
            verts.append([float(x) for x in ln.split()[1:4]])
        elif ln.startswith("vt "):
            uvs.append([float(x) for x in ln.split()[1:3]])
        elif ln.startswith("g "):
            parts = ln.split()
            cur_group = parts[1] if len(parts) > 1 else "default"
        elif ln.startswith("f "):
            parts = ln.split()[1:]
            quads_v.append([int(p.split("/")[0]) - 1 for p in parts])
            quads_vt.append([int(p.split("/")[1]) - 1 for p in parts])
            quad_groups.append(cur_group)

    obj_v = np.asarray(verts, dtype=np.float64)
    vt_arr = np.asarray(uvs, dtype=np.float64)

    # Exact sagittal vertex partner lookup on quantized coordinates (max d = 0.0).
    quant = {
        (round(float(p[0]), 5), round(float(p[1]), 5), round(float(p[2]), 5)): idx
        for idx, p in enumerate(obj_v)
    }
    mirror_partners = np.array(
        [
            quant.get(
                (round(float(-p[0]), 5), round(float(p[1]), 5), round(float(p[2]), 5)),
                idx,
            )
            for idx, p in enumerate(obj_v)
        ],
        dtype=np.int32,
    )

    # Quad-level +X -> -X shared-texel UV mirroring (UV.md U3/U10).
    pos_poly_map: dict[frozenset[int], dict[int, int]] = {}
    for vi, ti in zip(quads_v, quads_vt):
        xs = obj_v[vi, 0]
        if (xs >= -1e-5).all() and (xs > 1e-5).any():
            pos_poly_map[frozenset(vi)] = dict(zip(vi, ti))

    sym_quads_vt: list[list[int]] = []
    for vi, ti in zip(quads_v, quads_vt):
        xs = obj_v[vi, 0]
        if (xs <= 1e-5).all() and (xs < -1e-5).any():
            mset = frozenset(int(mirror_partners[v]) for v in vi)
            pmap = pos_poly_map.get(mset)
            if pmap is not None:
                sym_quads_vt.append([pmap[int(mirror_partners[v])] for v in vi])
                continue
        sym_quads_vt.append(ti)

    tris_v: list[list[int]] = []
    tris_vt_raw: list[list[int]] = []
    tris_vt_sym: list[list[int]] = []
    tri_groups: list[str] = []
    for vi, ti_raw, ti_sym, grp in zip(quads_v, quads_vt, sym_quads_vt, quad_groups):
        for k in range(1, len(vi) - 1):
            tris_v.append([vi[0], vi[k], vi[k + 1]])
            tris_vt_raw.append([ti_raw[0], ti_raw[k], ti_raw[k + 1]])
            tris_vt_sym.append([ti_sym[0], ti_sym[k], ti_sym[k + 1]])
            tri_groups.append(grp)

    group_names = np.array(sorted(set(tri_groups)), dtype="<U32")
    g_to_id = {str(g): i for i, g in enumerate(group_names)}
    group_ids = np.array([g_to_id[g] for g in tri_groups], dtype=np.int16)

    return {
        "obj_verts": obj_v,
        "uvs": vt_arr,
        "triangles": np.asarray(tris_v, dtype=np.int32),
        "uv_triangles": np.asarray(tris_vt_sym, dtype=np.int32),
        "uv_triangles_raw": np.asarray(tris_vt_raw, dtype=np.int32),
        "mirror_partners": mirror_partners,
        "face_group_names": group_names,
        "face_group_ids": group_ids,
    }


def load_base_obj(base_obj_path: Path | None = None) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """Load base.obj vertices, vt UVs, UV face indices, and OBJ face groups."""
    if base_obj_path is not None and base_obj_path.is_file():
        lines = base_obj_path.read_text(encoding="utf-8").splitlines()
        parsed = _parse_obj_lines(lines)
    elif MPFB_ZIP.is_file():
        with zipfile.ZipFile(MPFB_ZIP) as z:
            lines = z.read("mpfb/data/3dobjs/base.obj").decode("utf-8").splitlines()
        parsed = _parse_obj_lines(lines)
    elif UV_SOURCE_NPZ.is_file():
        with np.load(UV_SOURCE_NPZ) as src:
            parsed = {k: src[k].copy() for k in src.files}
    else:
        raise FileNotFoundError(
            f"Neither {MPFB_ZIP} nor {UV_SOURCE_NPZ} found; pass --base-obj <path>"
        )
    obj = parsed["obj_verts"]
    # frame 1: (x, z_obj, y_obj) * 0.1 m — the builders' canonical frame
    pos = np.stack([obj[:, 0], obj[:, 2], obj[:, 1]], axis=1) * DM_M
    return pos, parsed


def compute_region_masks(
    pos_frame1: np.ndarray,
    mirror_partners: np.ndarray,
    body_end: int = BODY_END,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute canonical vertex region masks in frame 1 [width(x), depth(y), height(z)].

    Regions follow APP_BLUEPRINT §9.5 + MARKINGS.md §3 and are strictly
    symmetrized across ``mirror_partners`` so paired sagittal vertices always
    carry identical region membership.
    """
    n_verts = len(pos_frame1)
    x = pos_frame1[:, 0]
    y = pos_frame1[:, 1]
    z = pos_frame1[:, 2]
    ax = np.abs(x)
    is_body = np.arange(n_verts) < body_end

    # Anatomical zones on MakeHuman hm08 frame 1 (z in [-0.817, +0.849] m)
    in_head = is_body & (z > 0.62) & (ax < 0.13)
    in_ear = in_head & (z > 0.67) & (z < 0.76) & (ax > 0.082) & (y > -0.01) & (y < 0.065)
    in_scalp = in_head & ~in_ear & ((z > 0.755) | ((z > 0.66) & (y < 0.035)))
    in_head_top = in_head & (z > 0.745)
    in_muzzle = in_head & (z >= 0.62) & (z <= 0.708) & (y > 0.085) & (ax < 0.058)
    in_cheeks = in_head & ~in_ear & ~in_muzzle & (z >= 0.635) & (z <= 0.725) & (y >= 0.035) & (ax >= 0.038)
    in_face = in_head & ~in_ear & (z >= 0.625) & (z <= 0.765) & (y >= 0.045)
    in_ruff = is_body & (z > 0.525) & (z <= 0.635) & (ax < 0.145)

    in_hands = is_body & (ax > 0.405) & (z > 0.08)
    in_arms = is_body & ~in_hands & (ax >= 0.195) & (z > 0.12)
    in_torso = is_body & ~in_arms & ~in_hands & (z > 0.10) & (z <= 0.545) & (ax < 0.22)
    in_torso_front = in_torso & (y >= 0.015)
    in_torso_back = in_torso & (y < 0.015)
    in_pelvis = is_body & (z > -0.095) & (z <= 0.105) & (ax < 0.21)
    # Tail-base anchor patch on dorsal sacrum/coccyx for tail region lookups on biped base
    in_tail = in_pelvis & (z > -0.04) & (z <= 0.07) & (y < -0.055) & (ax < 0.055)
    in_feet = is_body & (z <= -0.735)
    in_legs = is_body & ~in_feet & (z > -0.735) & (z <= -0.095)

    raw_masks = {
        "scalp": in_scalp,
        "head.top": in_head_top,
        "head.face": in_face,
        "muzzle": in_muzzle,
        "cheeks": in_cheeks,
        "ruff": in_ruff,
        "ears.inner": in_ear & (y >= 0.036),
        "ears.back": in_ear & (y < 0.036),
        "torso.front": in_torso_front,
        "torso.back": in_torso_back,
        "arms": in_arms,
        "legs": in_legs,
        "tail": in_tail,
        "pelvis": in_pelvis,
        "hands": in_hands,
        "feet": in_feet,
    }
    mat = np.zeros((n_verts, len(UV_REGION_NAMES)), dtype=bool)
    for col, name in enumerate(UV_REGION_NAMES):
        m = raw_masks[name]
        # Enforce exact bilateral symmetry across mirror_partners
        m = m | m[mirror_partners]
        mat[:, col] = m
    return np.array(UV_REGION_NAMES, dtype="<U24"), mat


def verify_uv_symmetry(
    triangles: np.ndarray,
    uvs: np.ndarray,
    uv_triangles: np.ndarray,
    mirror_partners: np.ndarray,
) -> dict:
    """Measure shared-texel UV mirror compliance per UV.md §5 U1/U3."""
    if not np.isfinite(uvs).all():
        raise AssertionError("UV coordinates contain NaN or Inf")
    u_min, v_min = float(uvs[:, 0].min()), float(uvs[:, 1].min())
    u_max, v_max = float(uvs[:, 0].max()), float(uvs[:, 1].max())
    if u_min < 0.0 or v_min < 0.0 or u_max > 1.0 or v_max > 1.0:
        raise AssertionError(f"UVs fall outside single [0, 1] tile: {(u_min, v_min, u_max, v_max)}")

    vuv: dict[int, np.ndarray] = {}
    for tri_v, tri_uv in zip(triangles, uv_triangles):
        for vi, uvi in zip(tri_v, tri_uv):
            vi_int = int(vi)
            if vi_int not in vuv:
                vuv[vi_int] = uvs[int(uvi)]

    pairs = 0
    good_s = 0
    du_list: list[float] = []
    dv_list: list[float] = []
    for vi, uv_i in vuv.items():
        vj = int(mirror_partners[vi])
        if vj in vuv:
            pairs += 1
            uv_j = vuv[vj]
            du = abs(float(uv_i[0] - uv_j[0]))
            dv = abs(float(uv_i[1] - uv_j[1]))
            du_list.append(du)
            dv_list.append(dv)
            if du < 0.02 and dv < 0.02:
                good_s += 1
    pct = round(100.0 * good_s / max(pairs, 1), 2)
    if pct < 90.0:
        raise AssertionError(f"Shared-texel mirror symmetry {pct}% < 90.0% gate (UV.md U3)")
    return {
        "vt_count": int(len(uvs)),
        "uv_triangles": int(len(uv_triangles)),
        "mirror_convention": "shared_texel",
        "paired_vertices": pairs,
        "shared_texel_within_0.02_pct": pct,
        "mean_abs_du": round(float(np.mean(du_list)), 6),
        "mean_abs_dv": round(float(np.mean(dv_list)), 6),
        "bounds": {
            "u": [round(u_min, 6), round(u_max, 6)],
            "v": [round(v_min, 6), round(v_max, 6)],
        },
    }


def align_grounded(grounded: np.ndarray, raw: np.ndarray) -> tuple[np.ndarray, list[float], dict]:
    body_raw = raw[:len(grounded)]
    off_xy = np.median(grounded - body_raw, axis=0)[:2]
    off_z = grounded[:, 2].min() - body_raw[:, 2].min()
    offset = np.array([off_xy[0], off_xy[1], off_z])
    aligned_body = grounded - offset
    resid = np.linalg.norm(aligned_body - body_raw, axis=1)
    full = raw.copy()
    full[:len(grounded)] = aligned_body
    stats = {
        "p50_cm": float(np.percentile(resid, 50) * 100),
        "p95_cm": float(np.percentile(resid, 95) * 100),
        "max_cm": float(resid.max() * 100),
    }
    return full, [float(x) for x in offset], stats


# ---------------------------------------------------------------------------
# Body mesh labelling & smooth weights (from build_coupling_validation.py)
# ---------------------------------------------------------------------------

def compute_axis(pos: np.ndarray, gate: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    if gate is None:
        gate = np.ones(len(pos), bool)
    hgt = pos[:, 2]
    lo, hi = float(hgt[gate].min()), float(hgt[gate].max())
    edges = np.linspace(lo, hi, 81)
    ctr = 0.5 * (edges[:-1] + edges[1:])
    axis = np.full((len(ctr), 2), np.nan)
    for i, (a, b) in enumerate(zip(edges[:-1], edges[1:])):
        m = gate & (hgt >= a) & (hgt < b) & (np.abs(pos[:, 0]) < 0.23)
        if m.sum() >= 4:
            axis[i] = [
                0.5 * (pos[m, 0].min() + pos[m, 0].max()),
                0.5 * (pos[m, 1].min() + pos[m, 1].max()),
            ]
    ok = ~np.isnan(axis[:, 0])
    for c in range(2):
        axis[:, c] = np.interp(ctr, ctr[ok], axis[ok, c])
    k = np.ones(5) / 5.0
    for c in range(2):
        axis[:, c] = np.convolve(np.pad(axis[:, c], 2, mode="edge"), k, "valid")
    return ctr, axis


def torso_params(pos: np.ndarray, crotch: float, neck: float):
    ctr, axis = compute_axis(pos, np.ones(len(pos), bool))
    ax = np.stack([
        np.interp(pos[:, 2], ctr, axis[:, 0]),
        np.interp(pos[:, 2], ctr, axis[:, 1]),
    ], axis=1)
    rel = pos[:, :2] - ax
    r = np.linalg.norm(rel, axis=1)
    theta = np.arctan2(rel[:, 0], rel[:, 1])
    h = (pos[:, 2] - crotch) / (neck - crotch)
    return h, theta, r, ax, ctr, axis


def build_edges(tris: np.ndarray, max_vert: int | None = None) -> np.ndarray:
    edges_set: set[tuple[int, int]] = set()
    for a, b, c in tris:
        ia, ib, ic = int(a), int(b), int(c)
        for u, v in ((ia, ib), (ib, ic), (ic, ia)):
            if max_vert is None or (u < max_vert and v < max_vert):
                if u != v:
                    edges_set.add((min(u, v), max(u, v)))
    if not edges_set:
        return np.zeros((0, 2), dtype=np.int32)
    return np.array(sorted(edges_set), dtype=np.int32)


def lap_smooth(x: np.ndarray, mask: np.ndarray, edges: np.ndarray, iters: int = 3) -> np.ndarray:
    out = x.astype(np.float64, copy=True)
    cnt = np.ones(len(out), dtype=np.float64)
    np.add.at(cnt, edges[:, 0], 1.0)
    np.add.at(cnt, edges[:, 1], 1.0)
    div = cnt[:, None] if out.ndim == 2 else cnt
    m = mask[:, None] if out.ndim == 2 else mask
    for _ in range(iters):
        acc = out.copy()
        np.add.at(acc, edges[:, 0], out[edges[:, 1]])
        np.add.at(acc, edges[:, 1], out[edges[:, 0]])
        out = np.where(m, acc / div, out)
    return out


def compute_body_weights(
    pos: np.ndarray,
    tris: np.ndarray,
    crotch: float,
    neck: float,
    body_end: int = BODY_END,
) -> dict[str, np.ndarray]:
    """Derive smooth per-vertex macro-region (4) and regional-tissue (12)
    weights per build_coupling_validation.py:L989-L1012."""
    nb = len(pos)
    body_mask = np.zeros(nb, dtype=bool)
    body_mask[:body_end] = True
    edges = build_edges(tris, body_end)

    z = pos[:, 2]
    h, th, r, ax, ctr, axis = torso_params(pos, crotch, neck)
    rel = pos[:, :2] - ax

    # Radial torso envelope (92nd percentile) to split arms/legs/torso cleanly
    z_edges = np.arange(z.min() - 0.005, z.max() + 0.011, 0.01)
    prof = np.full(len(z_edges) - 1, np.nan)
    for i, (a, b) in enumerate(zip(z_edges[:-1], z_edges[1:])):
        m = (z >= a) & (z < b) & (r < 0.23)
        if m.sum() > 8:
            prof[i] = np.percentile(r[m], 92)
    zc = 0.5 * (z_edges[:-1] + z_edges[1:])
    ok = ~np.isnan(prof)
    r92 = np.interp(z, zc[ok], prof[ok])
    side = np.sign(rel[:, 0])

    arm = (
        (r > r92 + 0.010)
        & (z > crotch - 0.02)
        & (z < neck + 0.05)
        & (side != 0)
        & (np.abs(rel[:, 0]) > 0.7 * r)
        & body_mask
    )
    leg = (z < crotch - 0.008) & ~arm & body_mask
    torso = ~arm & ~leg & body_mask

    # 1. Exact macro-region map from build_coupling_validation.py:L989-L1012
    macro = np.zeros(nb, dtype=np.int32)  # 0: chest
    macro[torso & (h >= 0.44) & (h < 0.70) & (np.abs(th) <= 2.2)] = 1  # waist
    macro[torso & (h >= 0.02) & (h < 0.44)] = 2                        # hips_glutes
    macro[torso & (h < 0.02)] = 3                                      # thighs
    macro[leg] = 3
    macro[arm] = 0

    macro_oh = np.eye(len(MACRO_NAMES), dtype=np.float64)[macro]
    macro_weights = lap_smooth(macro_oh, body_mask, edges, iters=3)
    # Normalise rows for strict partition of unity
    msum = macro_weights.sum(axis=1, keepdims=True)
    macro_weights = np.divide(macro_weights, msum, out=macro_oh, where=msum > 1e-12)

    # 2. 12-region anatomical partition (matching muscle_tissue.regional_tissue.json)
    reg_idx = {name: i for i, name in enumerate(REGION_NAMES)}
    region = np.full(nb, reg_idx["chest"], dtype=np.int32)

    # Torso sub-regions
    region[torso & (h >= 0.96)] = reg_idx["neck"]
    region[torso & (h >= 0.38) & (h < 0.96) & (np.abs(th) > 2.20)] = reg_idx["back"]
    region[torso & (h >= 0.70) & (h < 0.96) & (np.abs(th) > 1.85)] = reg_idx["back"]
    waist_band = torso & (h >= 0.44) & (h < 0.70) & (np.abs(th) <= 2.20)
    region[waist_band & (np.abs(th) <= 0.95)] = reg_idx["abdomen"]
    region[waist_band & (np.abs(th) > 0.95)] = reg_idx["flanks"]
    region[torso & (h >= 0.02) & (h < 0.44)] = reg_idx["glutes"]
    region[torso & (h < 0.02)] = reg_idx["thigh"]

    # Arm sub-regions: upper_arm, forearm, hand via PCA elbow/wrist landmarks
    for sgn in (1.0, -1.0):
        am = arm & (side == sgn)
        if am.sum() > 60:
            P = pos[am]
            c = P.mean(axis=0)
            _, _, vt = np.linalg.svd(P - c, full_matrices=False)
            a = vt[0]
            s = (P - c) @ a
            e1 = P[s > np.percentile(s, 92)]
            e0 = P[s < np.percentile(s, 8)]
            d1 = np.mean(np.abs(e1[:, 0] - np.interp(e1[:, 2], ctr, axis[:, 0])))
            d0 = np.mean(np.abs(e0[:, 0] - np.interp(e0[:, 2], ctr, axis[:, 0])))
            if d0 > d1:
                a, s = -a, -s
            u = s - s.min()
            span = float(u.max())
            nbins = 28
            bins = np.linspace(0, span, nbins + 1)
            rad = np.full(nbins, np.nan)
            for bi in range(nbins):
                bm = (u >= bins[bi]) & (u < bins[bi + 1])
                if bm.sum() > 3:
                    rad[bi] = np.mean(np.linalg.norm((P[bm] - c) - np.outer(s[bm], a), axis=1))
            okb = ~np.isnan(rad)
            rad = np.interp(np.arange(nbins), np.where(okb)[0], rad[okb])
            bc = 0.5 * (bins[:-1] + bins[1:])
            elo_mask = (bc > 0.30 * span) & (bc < 0.65 * span)
            elb_u = float(bc[elo_mask][np.argmin(rad[elo_mask])])
            wlo_mask = (bc > 0.72 * span) & (bc < 0.94 * span)
            wri_u = float(bc[wlo_mask][np.argmin(rad[wlo_mask])])
            am_idx = np.where(am)[0]
            region[am_idx[u < elb_u]] = reg_idx["upper_arm"]
            region[am_idx[(u >= elb_u) & (u < wri_u)]] = reg_idx["forearm"]
            region[am_idx[u >= wri_u]] = reg_idx["hand"]

        lg = leg & (side == sgn)
        if lg.sum() > 60:
            P = pos[lg]
            top = P[P[:, 2] > crotch - 0.09]
            hip_off = float(np.median(np.abs(top[:, 0] - np.interp(top[:, 2], ctr, axis[:, 0])))) if len(top) else 0.09
            H = np.array([
                np.interp(crotch, ctr, axis[:, 0]) + sgn * hip_off,
                np.interp(crotch, ctr, axis[:, 1]),
                crotch + 0.005,
            ])
            low = P[P[:, 2] <= np.percentile(P[:, 2], 3)]
            A = low.mean(axis=0)
            hv = A - H
            hl = float(np.linalg.norm(hv))
            ah = hv / hl
            t = (P - H) @ ah
            rad = np.linalg.norm((P - H) - np.outer(t, ah), axis=1)
            nbins = 24
            bins = np.linspace(0, hl, nbins + 1)
            prof2 = np.full(nbins, np.nan)
            for bi in range(nbins):
                bm = (t >= bins[bi]) & (t < bins[bi + 1])
                if bm.sum() > 3:
                    prof2[bi] = np.mean(rad[bm])
            okb = ~np.isnan(prof2)
            prof2 = np.interp(np.arange(nbins), np.where(okb)[0], prof2[okb])
            bc = 0.5 * (bins[:-1] + bins[1:])
            klo_mask = (bc > 0.35 * hl) & (bc < 0.65 * hl)
            knee_t = float(bc[klo_mask][np.argmin(prof2[klo_mask])])
            ankle_t = 0.88 * hl
            lg_idx = np.where(lg)[0]
            region[lg_idx[t < knee_t]] = reg_idx["thigh"]
            region[lg_idx[(t >= knee_t) & (t < ankle_t)]] = reg_idx["calf"]
            region[lg_idx[t >= ankle_t]] = reg_idx["foot"]

    reg_oh = np.eye(len(REGION_NAMES), dtype=np.float64)[region]
    region_weights = lap_smooth(reg_oh, body_mask, edges, iters=3)
    rsum = region_weights.sum(axis=1, keepdims=True)
    region_weights = np.divide(region_weights, rsum, out=reg_oh, where=rsum > 1e-12)

    return {
        "macro_weights": macro_weights.astype(np.float64),
        "region_weights": region_weights.astype(np.float64),
        "torso_h": h.astype(np.float64),
        "torso_theta": th.astype(np.float64),
        "torso_axis_xy": ax.astype(np.float64),
        "torso_mask": torso,
        "body_edges": edges,
    }


def load_or_extract_fem_pos() -> tuple[np.ndarray, list[float], dict]:
    if MPFB_ZIP.is_file():
        with zipfile.ZipFile(MPFB_ZIP) as z:
            lines = z.read("mpfb/data/3dobjs/base.obj").decode().splitlines()
        obj = np.array(
            [[float(x) for x in ln.split()[1:4]] for ln in lines if ln.startswith("v ")],
            dtype=np.float64,
        )
        raw = np.stack([obj[:, 0], obj[:, 2], obj[:, 1]], axis=1) * DM_M
        macro = np.load(FP_WORK / "mh_macro_base.npz")["pos_canonical_m"].astype(np.float64)
        body_raw = raw[:len(macro)]
        off_xy = np.median(macro - body_raw, axis=0)[:2]
        off_z = macro[:, 2].min() - body_raw[:, 2].min()
        offset = np.array([off_xy[0], off_xy[1], off_z])
        aligned_body = macro - offset
        resid = np.linalg.norm(aligned_body - body_raw, axis=1)
        full = raw.copy()
        full[:len(macro)] = aligned_body
        stats = {
            "p50_cm": float(np.percentile(resid, 50) * 100),
            "p95_cm": float(np.percentile(resid, 95) * 100),
            "max_cm": float(resid.max() * 100),
        }
        return full, [float(x) for x in offset], stats

    # Self-contained fallback using shipped canonical hm08 package + json metadata
    with np.load(OUT / "makehuman_hm08.npz") as cur:
        full = cur["positions"].astype(np.float64)
    prev_rec = json.loads((OUT / "makehuman_hm08.json").read_text(encoding="utf-8"))
    align = prev_rec.get("alignment", {})
    return (
        full,
        list(align.get("offset_m", [0.0, 0.0, 0.81676])),
        dict(align.get("residual_cm", {"p50_cm": 3.2, "p95_cm": 5.1, "max_cm": 6.2})),
    )


def parse_target_delta(path: Path, n_verts: int) -> np.ndarray:
    out = np.zeros((n_verts, 3), dtype=np.float64)
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        vid = int(parts[0])
        if vid >= n_verts:
            continue
        dx, dy, dz = float(parts[1]), float(parts[2]), float(parts[3])
        out[vid, 0] = dx * DM_M
        out[vid, 1] = dz * DM_M
        out[vid, 2] = dy * DM_M
    return out


# ---------------------------------------------------------------------------
# Head v5 extraction from neutral_base_head_v5.blend
# ---------------------------------------------------------------------------

def _cstr(buf: bytes, start: int, maxlen: int = 128) -> str:
    return buf[start:start + maxlen].split(b"\x00", 1)[0].decode("utf-8", errors="replace")


def _extract_blend_v400_meshes(b: bytes) -> dict[str, tuple[np.ndarray, list[tuple[int, ...]], np.ndarray]]:
    """Parse Blender 4.x (BLENDER-v400) uncompressed DNA datablocks."""
    blocks = []
    id_by_old: dict[int, int] = {}
    off = 12
    while off + 24 <= len(b):
        code = b[off:off + 4]
        size, old, sdna, count = struct.unpack_from("<iQii", b, off + 4)
        doff = off + 24
        if code == b"ENDB":
            break
        blocks.append((code, sdna, old, size, count, doff))
        if code != b"DATA" and old:
            id_by_old[old] = len(blocks) - 1
        off = doff + size

    meshes: dict[str, tuple[np.ndarray, list[tuple[int, ...]], np.ndarray]] = {}
    for code, sdna, old, length, nr, doff in blocks:
        if code != b"OB\x00\x00":
            continue
        ob_name = _cstr(b, doff + 40, 66)[2:]
        dptr = struct.unpack_from("<Q", b, doff + 376)[0]
        loc = np.array(struct.unpack_from("<3f", b, doff + 584), dtype=np.float64)
        if dptr not in id_by_old:
            continue
        midx = id_by_old[dptr]
        if blocks[midx][0] != b"ME\x00\x00":
            continue
        moff = blocks[midx][5]
        local: dict[int, tuple[int, int, int, int]] = {}
        j = midx + 1
        while j < len(blocks) and blocks[j][0] == b"DATA":
            _, d_sdna, d_old, d_len, d_nr, d_off = blocks[j]
            local[d_old] = (d_sdna, d_len, d_nr, d_off)
            j += 1
        tv, te, tp, tl = struct.unpack_from("<4i", b, moff + 224)
        poi_ptr = struct.unpack_from("<Q", b, moff + 240)[0]

        v_lptr = struct.unpack_from("<Q", b, moff + 248)[0]
        v_tot = struct.unpack_from("<i", b, moff + 248 + 220)[0]
        pos_off = None
        if v_lptr in local:
            v_loff = local[v_lptr][3]
            for i in range(v_tot):
                lname = _cstr(b, v_loff + i * 128 + 32, 68)
                ldptr = struct.unpack_from("<Q", b, v_loff + i * 128 + 104)[0]
                if lname == "position" and ldptr in local:
                    pos_off = local[ldptr][3]

        l_lptr = struct.unpack_from("<Q", b, moff + 992)[0]
        l_tot = struct.unpack_from("<i", b, moff + 992 + 220)[0]
        cv_off = None
        if l_lptr in local:
            l_loff = local[l_lptr][3]
            for i in range(l_tot):
                lname = _cstr(b, l_loff + i * 128 + 32, 68)
                ldptr = struct.unpack_from("<Q", b, l_loff + i * 128 + 104)[0]
                if lname == ".corner_vert" and ldptr in local:
                    cv_off = local[ldptr][3]

        if pos_off is None or cv_off is None or poi_ptr not in local:
            raise RuntimeError(f"Missing CustomData layer in {ob_name}")
        pos = np.frombuffer(b, dtype="<f4", count=tv * 3, offset=pos_off).reshape(tv, 3).astype(np.float64)
        poi = np.frombuffer(b, dtype="<i4", count=tp + 1, offset=local[poi_ptr][3])
        cvert = np.frombuffer(b, dtype="<i4", count=tl, offset=cv_off)
        faces = [tuple(int(v) for v in cvert[poi[fi]:poi[fi + 1]]) for fi in range(tp)]
        meshes[ob_name] = (pos, faces, loc)
    return meshes


def extract_head_v5_blend(blend_path: Path) -> dict[str, tuple[np.ndarray, list[tuple[int, ...]], np.ndarray]]:
    """Parse uncompressed Blender 4.x/5.x DNA datablocks to recover exact unsplit
    vertices, polygon loops, and object locations matching groups.json."""
    b = blend_path.read_bytes()
    if b.startswith(b"BLENDER-v400"):
        return _extract_blend_v400_meshes(b)
    if not b.startswith(b"BLENDER17-01"):
        raise RuntimeError(f"Unexpected .blend header in {blend_path}: {b[:16]!r}")
    blocks = []
    id_by_old: dict[int, int] = {}
    off = 17
    while off + 32 <= len(b):
        code, sdna, old, length, nr = struct.unpack_from("<4siQqq", b, off)
        doff = off + 32
        if code == b"ENDB":
            break
        blocks.append((code, sdna, old, length, nr, doff))
        if code != b"DATA" and old:
            id_by_old[old] = len(blocks) - 1
        off = doff + length

    meshes: dict[str, tuple[np.ndarray, list[tuple[int, ...]], np.ndarray]] = {}
    for code, sdna, old, length, nr, doff in blocks:
        if code != b"OB\x00\x00":
            continue
        ob_name = _cstr(b, doff + 40, 66)[2:]
        dptr = struct.unpack_from("<Q", b, doff + 560)[0]
        loc = np.array(struct.unpack_from("<3f", b, doff + 744), dtype=np.float64)
        if dptr not in id_by_old:
            continue
        midx = id_by_old[dptr]
        if blocks[midx][0] != b"ME\x00\x00":
            continue
        moff = blocks[midx][5]
        local: dict[int, tuple[int, int, int, int]] = {}
        j = midx + 1
        while j < len(blocks) and blocks[j][0] == b"DATA":
            _, d_sdna, d_old, d_len, d_nr, d_off = blocks[j]
            local[d_old] = (d_sdna, d_len, d_nr, d_off)
            j += 1
        tv, te, tp, tl = struct.unpack_from("<4i", b, moff + 432)
        poi_ptr, as_ptr = struct.unpack_from("<2Q", b, moff + 448)
        acnt, aoff = local[as_ptr][2], local[as_ptr][3]
        attrs: dict[str, tuple[int, int]] = {}
        for i in range(acnt):
            ao = aoff + i * 24
            nptr, dtype, dom, stype = struct.unpack_from("<Qhbb", b, ao)
            adptr = struct.unpack_from("<Q", b, ao + 16)[0]
            aname = _cstr(b, local[nptr][3])
            raw_ptr, _, cnt = struct.unpack_from("<QQq", b, local[adptr][3])
            if stype == 0 and raw_ptr in local:
                attrs[aname] = (cnt, local[raw_ptr][3])
        pos = np.frombuffer(
            b, dtype="<f4", count=tv * 3, offset=attrs["position"][1]
        ).reshape(tv, 3).astype(np.float64)
        poi = np.frombuffer(b, dtype="<i4", count=tp + 1, offset=local[poi_ptr][3])
        cvert = np.frombuffer(b, dtype="<i4", count=tl, offset=attrs[".corner_vert"][1])
        faces = [tuple(int(v) for v in cvert[poi[fi]:poi[fi + 1]]) for fi in range(tp)]
        meshes[ob_name] = (pos, faces, loc)
    return meshes


def triangulate_faces(faces: list[tuple[int, ...]]) -> np.ndarray:
    tris: list[tuple[int, int, int]] = []
    for f in faces:
        v0 = f[0]
        for k in range(1, len(f) - 1):
            tris.append((v0, f[k], f[k + 1]))
    return np.asarray(tris, dtype=np.int32)


def update_head_v5_glb_with_underlayers(
    glb_path: Path,
    underlayers: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]],
) -> None:
    """Ensure neutral_base_head_v5.glb exports Skull, Muscles, and SkullMandible
    alongside the 21 surface/part nodes (matching build_v5.py FINAL)."""
    raw = glb_path.read_bytes()
    jlen = struct.unpack_from("<I", raw, 12)[0]
    gltf = json.loads(raw[20:20 + jlen].decode("utf-8"))
    bin_blob = bytearray(raw[28 + jlen:])

    existing_names = {n.get("name") for n in gltf.get("nodes", [])}

    def pad4(buf: bytes) -> bytes:
        return buf + b"\x00" * (-len(buf) % 4)

    def append_view(arr: np.ndarray, target: int) -> int:
        if len(bin_blob) % 4:
            bin_blob.extend(b"\x00" * (-len(bin_blob) % 4))
        boff = len(bin_blob)
        bbytes = arr.tobytes()
        bin_blob.extend(pad4(bbytes))
        bv_idx = len(gltf["bufferViews"])
        gltf["bufferViews"].append({
            "buffer": 0,
            "byteOffset": boff,
            "byteLength": len(bbytes),
            "target": target,
        })
        return bv_idx

    scene_nodes = gltf["scenes"][gltf.get("scene", 0)]["nodes"]
    for name, (pos_local_zup, tris, loc_zup) in underlayers.items():
        if name in existing_names:
            continue
        # Blender Z-up (x, y, z) -> glTF Y-up (x, z, -y)
        pos_gltf = np.stack(
            [pos_local_zup[:, 0], pos_local_zup[:, 2], -pos_local_zup[:, 1]],
            axis=1,
        ).astype(np.float32)
        tris_u32 = np.ascontiguousarray(tris, dtype=np.uint32)
        v0, v1, v2 = pos_gltf[tris_u32[:, 0]], pos_gltf[tris_u32[:, 1]], pos_gltf[tris_u32[:, 2]]
        fn = np.cross(v1 - v0, v2 - v0)
        fl = np.linalg.norm(fn, axis=1, keepdims=True)
        fn = np.divide(fn, fl, out=np.zeros_like(fn), where=fl > 0)
        vn = np.zeros_like(pos_gltf)
        np.add.at(vn, tris_u32.ravel(), np.repeat(fn, 3, axis=0))
        vl = np.linalg.norm(vn, axis=1, keepdims=True)
        vn = np.divide(vn, vl, out=np.zeros_like(vn), where=vl > 0).astype(np.float32)

        bv_pos = append_view(np.ascontiguousarray(pos_gltf), 34962)
        bv_nrm = append_view(np.ascontiguousarray(vn), 34962)
        bv_idx = append_view(tris_u32, 34963)

        acc_pos = len(gltf["accessors"])
        gltf["accessors"].append({
            "bufferView": bv_pos,
            "componentType": 5126,
            "count": len(pos_gltf),
            "type": "VEC3",
            "min": pos_gltf.min(axis=0).tolist(),
            "max": pos_gltf.max(axis=0).tolist(),
        })
        acc_nrm = len(gltf["accessors"])
        gltf["accessors"].append({
            "bufferView": bv_nrm,
            "componentType": 5126,
            "count": len(vn),
            "type": "VEC3",
        })
        acc_idx = len(gltf["accessors"])
        gltf["accessors"].append({
            "bufferView": bv_idx,
            "componentType": 5125,
            "count": int(tris_u32.size),
            "type": "SCALAR",
        })
        mesh_idx = len(gltf["meshes"])
        gltf["meshes"].append({
            "name": name,
            "primitives": [{
                "attributes": {"POSITION": acc_pos, "NORMAL": acc_nrm},
                "indices": acc_idx,
                "mode": 4,
            }],
        })
        node_entry: dict = {"mesh": mesh_idx, "name": name}
        if np.linalg.norm(loc_zup) > 1e-7:
            node_entry["translation"] = [float(loc_zup[0]), float(loc_zup[2]), float(-loc_zup[1])]
        node_idx = len(gltf["nodes"])
        gltf["nodes"].append(node_entry)
        scene_nodes.append(node_idx)

    gltf["buffers"][0]["byteLength"] = len(bin_blob)
    raw_json = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    json_blob = raw_json + b" " * (-len(raw_json) % 4)
    with glb_path.open("wb") as fh:
        fh.write(struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(json_blob) + 8 + len(bin_blob)))
        fh.write(struct.pack("<I4s", len(json_blob), b"JSON"))
        fh.write(json_blob)
        fh.write(struct.pack("<I4s", len(bin_blob), b"BIN\x00"))
        fh.write(bin_blob)


def _build_layered_head_package(
    *,
    base_id: str,
    label: str,
    head_dir: Path,
    stem: str,
    aliases: list[str],
    alias_note: str,
    source_note: str,
    update_glb_underlayers: bool,
) -> None:
    raw_meshes = extract_head_v5_blend(head_dir / f"{stem}.blend")
    groups = json.loads((head_dir / f"{stem}.groups.json").read_text(encoding="utf-8"))

    jaw_hinge = raw_meshes["Jaw"][2].copy()
    tpos_local, tfaces, _ = raw_meshes["TissueHead"]
    jpos_local, jfaces, _ = raw_meshes["Jaw"]
    sk_local, sk_faces, _ = raw_meshes["Skull"]
    mu_local, mu_faces, _ = raw_meshes["Muscles"]
    skm_local, skm_faces, _ = raw_meshes["SkullMandible"]
    tu_local, _, _ = raw_meshes["TeethUpper"]

    # Recover exact 1-to-1 vertex index maps from Skull & Muscles -> TissueHead
    pal = float(tu_local[tu_local[:, 1] > 0.18, 2].max())
    tcent = np.array([tpos_local[list(f)].mean(axis=0) for f in tfaces])

    def muscle_test(c: np.ndarray) -> bool:
        tempo = -0.30 <= c[1] <= 0.06 and c[2] >= pal + 0.10 and abs(c[0]) >= 0.09
        mass = -0.12 <= c[1] <= 0.10 and pal - 0.01 <= c[2] <= pal + 0.11 and abs(c[0]) >= 0.115
        return bool(tempo or mass)

    mus_mask = np.array([muscle_test(c) for c in tcent], dtype=bool)

    def src_ids_for(faces: list[tuple[int, ...]], mask: np.ndarray) -> np.ndarray:
        used: dict[int, int] = {}
        order: list[int] = []
        for f, m in zip(faces, mask):
            if not m:
                continue
            for vid in f:
                if vid not in used:
                    used[vid] = len(order)
                    order.append(vid)
        return np.asarray(order, dtype=np.int32)

    sk_to_tissue_vid = src_ids_for(tfaces, ~mus_mask)
    mu_to_tissue_vid = src_ids_for(tfaces, mus_mask)
    skm_to_jaw_vid = np.arange(len(jpos_local), dtype=np.int32)

    assert len(sk_to_tissue_vid) == len(sk_local)
    assert len(mu_to_tissue_vid) == len(mu_local)
    assert len(skm_to_jaw_vid) == len(skm_local)

    sk_to_tissue_offset = (tpos_local[sk_to_tissue_vid] - sk_local).astype(np.float64)
    mu_to_tissue_offset = (tpos_local[mu_to_tissue_vid] - mu_local).astype(np.float64)
    skm_to_jaw_offset = (jpos_local - skm_local).astype(np.float64)

    layer_cal = {
        "format": "anthroforge.head_layers",
        "version": 1,
        "hinge_m": jaw_hinge.tolist(),
        "skull_to_tissue": {
            "source": "Skull",
            "target": "TissueHead",
            "target_vertex_indices": sk_to_tissue_vid.tolist(),
            "forward_offset_m": np.round(sk_to_tissue_offset, 7).tolist(),
        },
        "muscles_to_tissue": {
            "source": "Muscles",
            "target": "TissueHead",
            "target_vertex_indices": mu_to_tissue_vid.tolist(),
            "muscle_to_tissue_offset_m": np.round(mu_to_tissue_offset, 7).tolist(),
        },
        "mandible_to_jaw": {
            "source": "SkullMandible",
            "target": "Jaw",
            "target_vertex_indices": skm_to_jaw_vid.tolist(),
            "forward_offset_m": np.round(skm_to_jaw_offset, 7).tolist(),
        },
    }
    (head_dir / f"{stem}.layers.json").write_text(
        json.dumps(layer_cal, indent=2) + "\n", encoding="utf-8"
    )

    if update_glb_underlayers:
        update_head_v5_glb_with_underlayers(
            head_dir / f"{stem}.glb",
            {
                "Skull": (sk_local, triangulate_faces(sk_faces), np.zeros(3)),
                "Muscles": (mu_local, triangulate_faces(mu_faces), np.zeros(3)),
                "SkullMandible": (skm_local, triangulate_faces(skm_faces), jaw_hinge),
            },
        )

    inv_sk = {int(tvid): si for si, tvid in enumerate(sk_to_tissue_vid)}
    inv_mu = {int(tvid): mi for mi, tvid in enumerate(mu_to_tissue_vid)}
    full_groups: dict[str, dict[str, list[int]]] = {
        mname: {gname: [int(v) for v in idxs] for gname, idxs in gmap.items()}
        for mname, gmap in groups.items()
    }
    # Ensure backward-compatible EarBase_L/R group keys when v6 EarBaseCrease_L/R are used
    for side in ("L", "R"):
        ear_key = f"Ear_{side}"
        if ear_key in full_groups:
            eg = full_groups[ear_key]
            if f"EarBase_{side}" not in eg and f"EarBaseCrease_{side}" in eg:
                eg[f"EarBase_{side}"] = list(eg[f"EarBaseCrease_{side}"])
    full_groups["Skull"] = {
        gname: [inv_sk[int(v)] for v in idxs if int(v) in inv_sk]
        for gname, idxs in groups["TissueHead"].items()
    }
    full_groups["Muscles"] = {
        gname: [inv_mu[int(v)] for v in idxs if int(v) in inv_mu]
        for gname, idxs in groups["TissueHead"].items()
    }
    full_groups["SkullMandible"] = {
        gname: [int(v) for v in idxs]
        for gname, idxs in groups["Jaw"].items()
    }

    npz_arrays: dict[str, np.ndarray] = {}
    mesh_records: list[dict] = []
    all_order = list(HEAD_SURFACE_MESHES) + list(HEAD_PART_MESHES) + list(HEAD_ANATOMY_MESHES)
    for mname in all_order:
        pos_local, faces, loc = raw_meshes[mname]
        if mname == "SkullMandible":
            loc = jaw_hinge
        pos_world = (pos_local + loc).astype(np.float64)
        tris = triangulate_faces(faces)
        edges = build_edges(tris)
        role = (
            "surface" if mname in HEAD_SURFACE_MESHES
            else "anatomy" if mname in HEAD_ANATOMY_MESHES
            else "part"
        )
        npz_arrays[f"mesh__{mname}__positions"] = pos_world
        npz_arrays[f"mesh__{mname}__triangles"] = tris
        npz_arrays[f"mesh__{mname}__edges"] = edges
        npz_arrays[f"mesh__{mname}__uvs"] = generate_cylindrical_uvs(export_head_positions(pos_world))
        mesh_records.append({
            "name": mname,
            "role": role,
            "verts": int(len(pos_world)),
            "triangles": int(len(tris)),
        })

    th_pos = npz_arrays["mesh__TissueHead__positions"]
    th_tris = npz_arrays["mesh__TissueHead__triangles"]
    npz_arrays["positions"] = th_pos
    npz_arrays["triangles"] = th_tris
    npz_arrays["uvs"] = npz_arrays["mesh__TissueHead__uvs"]
    npz_arrays["navel"] = np.int64(-1)
    npz_arrays["body_end"] = np.int64(len(th_pos))

    npz_arrays["layer__skull_to_tissue_vid"] = sk_to_tissue_vid
    npz_arrays["layer__skull_to_tissue_offset"] = sk_to_tissue_offset
    npz_arrays["layer__muscles_to_tissue_vid"] = mu_to_tissue_vid
    npz_arrays["layer__muscles_to_tissue_offset"] = mu_to_tissue_offset
    npz_arrays["layer__mandible_to_jaw_vid"] = skm_to_jaw_vid
    npz_arrays["layer__mandible_to_jaw_offset"] = skm_to_jaw_offset
    npz_arrays["layer__jaw_hinge"] = jaw_hinge.astype(np.float64)

    np.savez(OUT / f"{base_id}.npz", **npz_arrays)

    head_rec = {
        "format": "anthroforge.base",
        "version": 1,
        "id": base_id,
        "kind": "head",
        "label": label,
        "package": f"{base_id}.npz",
        "aliases": aliases,
        "alias_note": alias_note,
        "topology": {
            "verts": int(len(th_pos)),
            "body_verts": int(len(th_pos)),
            "triangles": int(len(th_tris)),
            "total_meshes": len(mesh_records),
            "total_verts": int(sum(m["verts"] for m in mesh_records)),
            "total_triangles": int(sum(m["triangles"] for m in mesh_records)),
            "frame": f"canonical {base_id} Z-up metres (total skull length L = 1.000 m, "
                     "+X left, +Y forward, +Z up; Jaw/TeethLower/SkullMandible in unified head frame)",
        },
        "meshes": mesh_records,
        "neck_mount": {
            "target_body": "makehuman_hm08",
            "scale": [0.25, 0.25, 0.25],
            "translation": [0.0, 0.085, 0.715],
            "note": "Seats NeckSocketDisc onto the hm08 cervical column while keeping head mesh "
                    "buffers at canonical L = 1.0 m.",
        },
        "provenance": {
            "source": source_note,
            "licence": "build (own procedural derivation, CC0/authored)",
        },
        "vertex_groups": full_groups,
    }
    (OUT / f"{base_id}.json").write_text(json.dumps(head_rec, indent=2) + "\n", encoding="utf-8")
    print(f"{base_id} written: {len(mesh_records)} meshes, {head_rec['topology']['total_verts']} total verts")


def build_head_v5_package() -> None:
    _build_layered_head_package(
        base_id="base-head-v5",
        label="AnthroForge Neutral Mammalian Species Head v5",
        head_dir=HEAD_V5_DIR,
        stem="neutral_base_head_v5",
        aliases=["af_head_neutral_v2"],
        alias_note="af_head_neutral_v2 is the Character default head base id (core/character.py); "
                   "it resolves to base-head-v5.",
        source_note="anthroforge-v2/base-head-v5/neutral_base_head_v5.blend + BUILD_V5.md",
        update_glb_underlayers=True,
    )


def build_head_v6_package() -> None:
    _build_layered_head_package(
        base_id="base-head-v6",
        label="AnthroForge Neutral Mammalian Species Head v6 (Six-Canon Facial Topology & Occlusion)",
        head_dir=HEAD_V6_DIR,
        stem="neutral_base_head_v6",
        aliases=["af_head_neutral_v3"],
        alias_note="af_head_neutral_v3 resolves to base-head-v6 (six-canon orbital/nostril/lip/ear/TMJ topology).",
        source_note="anthroforge-v2/base-head-v6/neutral_base_head_v6.blend + BUILD_V6.md",
        update_glb_underlayers=False,
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--verify-existing", action="store_true",
                    help="verify shipped library/bases/*.npz packages without rewriting")
    ap.add_argument("--head-v6-only", action="store_true",
                    help="build only library/bases/base-head-v6.{npz,json} from neutral_base_head_v6.blend")
    ap.add_argument("--base-obj", type=Path, default=None,
                    help="Optional explicit path to MPFB2 base.obj")
    ap.add_argument("--save-uv-source", action="store_true",
                    help="Write library/bases/mpfb_hm08_uv_source.npz cache")
    ap.add_argument("--body-only", action="store_true",
                    help="Rebuild only the hm08 body base packages (skip base-head-v5)")
    args = ap.parse_args()
    if args.verify_existing:
        verify_existing_packages()
        return

    OUT.mkdir(parents=True, exist_ok=True)
    if args.head_v6_only:
        build_head_v6_package()
        return
    raw_pos, obj_data = load_base_obj(args.base_obj)
    if args.save_uv_source:
        np.savez_compressed(UV_SOURCE_NPZ, **obj_data)
        print("wrote UV source cache:", UV_SOURCE_NPZ)

    with np.load(FP_WORK / "correspondence.npz") as corr:
        tris_all = corr["mh_tris"].astype(np.int32)
        navel_fem = int(corr["navel_mh"])
        mh_crotch, mh_neck = [float(x) for x in corr["mh_landmarks"]]
    assert raw_pos.shape == (SOURCE_VERTS, 3), raw_pos.shape
    assert tris_all.shape == (36972, 3), tris_all.shape
    assert np.array_equal(tris_all, obj_data["triangles"]), (
        "base.obj triangulated faces disagree with correspondence.npz mh_tris"
    )
    body_tri_mask = (tris_all < BODY_END).all(axis=1)
    tris = tris_all[body_tri_mask]
    assert tris.shape == (BODY_TRIS, 3), tris.shape

    uvs = obj_data["uvs"].astype(np.float64)
    uv_triangles = obj_data["uv_triangles"].astype(np.int32)[body_tri_mask]
    mirror_partners = obj_data["mirror_partners"].astype(np.int32)[:BODY_END]
    assert (mirror_partners < BODY_END).all(), "body mirror partner outside BODY_END"
    face_group_names = obj_data["face_group_names"]
    face_group_ids = obj_data["face_group_ids"].astype(np.int16)[body_tri_mask]

    uv_stats = verify_uv_symmetry(tris, uvs, uv_triangles, mirror_partners)
    region_names, fem_regions = compute_region_masks(raw_pos[:BODY_END], mirror_partners, BODY_END)
    print("UV symmetry verified:", uv_stats)

    # ---- default macro (gender 0.5) -------------------------------------
    with np.load(FP_WORK / "mh_macro_base.npz") as macro_npz:
        macro = macro_npz["pos_canonical_m"].astype(np.float64)
    assert len(macro) == BODY_END
    fem, fem_off, fem_res = align_grounded(macro, raw_pos)
    fem_body = fem[:BODY_END].astype(np.float64)
    assert fem_body.shape == (BODY_END, 3), fem_body.shape
    print("feminine alignment offset (m):", fem_off, "residual:", fem_res)
    # Documented cross-check: p50 ~3.2 cm, max ~6.2 cm (MASCULINE_BASE.md).
    assert abs(fem_res["p50_cm"] - 3.2) < 1.0, fem_res
    assert abs(fem_res["max_cm"] - 6.2) < 1.5, fem_res
    verify_body_shell_volume("makehuman_hm08", fem_body, tris)

    with np.load(BARA_WORK / "bara_fields.npz") as bara:
        muscle_sub_hm08 = bara["muscle_core_canonical_m"][:BODY_END].astype(np.float64).copy()
    with np.load(FP_WORK / "belly_v51.npz", allow_pickle=True) as v51:
        tissue_lin_hm08 = v51["lin_v51_canonical_m"][:BODY_END].astype(np.float64).copy()
        tissue_sag_hm08 = v51["sag_v5_canonical_m"][:BODY_END].astype(np.float64).copy()
    with np.load(FP_WORK / "belly_v4.npz", allow_pickle=True) as v4:
        # d_posture_canonical_m in belly_v4 was authored at the 3.0 deg anchor
        posture_per_deg = (v4["d_posture_canonical_m"][:BODY_END].astype(np.float64) / 3.0).copy()

    fem_weights = compute_body_weights(fem_body, tris, mh_crotch, mh_neck, BODY_END)
    fem_rig = compute_hm08_rig_and_weights(
        fem_body,
        fem_weights["body_edges"],
        mh_crotch,
        mh_neck,
        region_weights=fem_weights["region_weights"],
        region_names=REGION_NAMES,
    )
    np.savez_compressed(
        OUT / "makehuman_hm08.npz",
        positions=fem_body,
        triangles=tris,
        navel=np.int64(navel_fem),
        body_end=np.int64(BODY_END),
        uvs=uvs,
        uv_triangles=uv_triangles,
        mirror_partners=mirror_partners,
        region_names=region_names,
        vertex_regions=fem_regions,
        face_group_names=face_group_names,
        face_group_ids=face_group_ids,
        muscle_substrate=muscle_sub_hm08,
        tissue_lin=tissue_lin_hm08,
        tissue_sag=tissue_sag_hm08,
        posture_tilt=posture_per_deg,
        **fem_weights,
        **fem_rig,
    )
    print("makehuman_hm08 written with smooth macro_weights, region_weights, UVs & 36-bone rig")

    # ---- masculine (gender 1.0) ------------------------------------------
    with np.load(MASC / "work" / "correspondence_masc.npz") as corrm:
        masc_pos = corrm["pos_neutral_canonical_m"].astype(np.float64)
        masc_tris_all = corrm["mh_tris"].astype(np.int32)
        navel_masc = int(corrm["navel_mh"])
        masc_crotch, masc_neck = (
            [float(x) for x in corrm["mh_landmarks"]]
            if "mh_landmarks" in corrm.files
            else [mh_crotch, mh_neck]
        )
    assert masc_pos.shape == (SOURCE_VERTS, 3), masc_pos.shape
    masc_body = masc_pos[:BODY_END].astype(np.float64)
    masc_tris = masc_tris_all[(masc_tris_all < BODY_END).all(axis=1)]
    assert masc_tris.shape == (BODY_TRIS, 3), masc_tris.shape
    assert np.array_equal(masc_tris, tris)
    verify_body_shell_volume("makehuman_hm08_masculine", masc_body, masc_tris)
    masc_weights = compute_body_weights(masc_body, masc_tris, masc_crotch, masc_neck, BODY_END)
    masc_rig = compute_hm08_rig_and_weights(
        masc_body,
        masc_weights["body_edges"],
        masc_crotch,
        masc_neck,
        region_weights=masc_weights["region_weights"],
        region_names=REGION_NAMES,
    )
    masc_belly = parse_target_delta(MASC / "body.belly.protrusion.target", BODY_END)
    # Decompose masculine belly/tissue using smooth limb supplement + sag share
    masc_sag = tissue_sag_hm08.copy()
    masc_lin = np.where(
        np.linalg.norm(masc_belly, axis=1, keepdims=True) > 1e-6,
        masc_belly - masc_sag,
        tissue_lin_hm08,
    )
    np.savez_compressed(
        OUT / "makehuman_hm08_masculine.npz",
        positions=masc_body,
        triangles=masc_tris,
        navel=np.int64(navel_masc),
        body_end=np.int64(BODY_END),
        uvs=uvs,
        uv_triangles=uv_triangles,
        mirror_partners=mirror_partners,
        region_names=region_names,
        vertex_regions=fem_regions,
        face_group_names=face_group_names,
        face_group_ids=face_group_ids,
        muscle_substrate=muscle_sub_hm08,
        tissue_lin=masc_lin.astype(np.float64),
        tissue_sag=masc_sag.astype(np.float64),
        posture_tilt=posture_per_deg,
        **masc_weights,
        **masc_rig,
    )
    print("makehuman_hm08_masculine written with smooth macro_weights, region_weights, UVs & 36-bone rig")

    region_counts = {
        str(nm): int(fem_regions[:, idx].sum())
        for idx, nm in enumerate(region_names)
    }

    # ---- base records ------------------------------------------------------
    def body_record(base_id: str, label: str, package: str, macro_note: str,
               source: str, extra: dict) -> dict:
        return {
            "format": "anthroforge.base",
            "version": 1,
            "id": base_id,
            "kind": "body",
            "label": label,
            "package": package,
            "topology": {
                "verts": BODY_END,
                "body_verts": BODY_END,
                "source_verts": SOURCE_VERTS,
                "triangles": BODY_TRIS,
                "vertex_order": "MPFB base.obj order; .target instances index this order",
                "frame": "frame 1 (base.obj canonical): (x, z_obj, y_obj) x 0.1 m, "
                         "metres, up = +axis2 in stored array order [width, depth, height] "
                         "as written by the proof builders (pos = [obj.x, obj.z, obj.y])",
                "macro_regions": list(MACRO_NAMES),
                "tissue_regions": list(REGION_NAMES),
                "has_uvs": True,
                "has_skin_weights": True,
                "has_joint_landmarks": True,
            },
            "rig": {
                "contract": "anthroforge-36",
                "joint_count": len(CONTRACT_BONES),
                "max_influences_per_vertex": 4,
                "joints": list(CONTRACT_BONES),
            },
            "uv": uv_stats,
            "regions": {
                "vocabulary": list(UV_REGION_NAMES),
                "vertex_counts": region_counts,
            },
            "macro": macro_note,
            "provenance": {"source": source, "licence": "CC0 (MakeHuman system assets via MPFB2)"},
            **extra,
        }

    fem_rec = body_record(
        "makehuman_hm08",
        "MakeHuman hm08 — default macro (gender 0.5)",
        "makehuman_hm08.npz",
        "MPFB get_default_macro_info_dict(): gender 0.5, age/muscle/weight/"
        "proportions/height/cupsize/firmness 0.5, race thirds. The base every "
        "v1-v5.2 belly, bara, definition and coupling proof was validated on.",
        "MPFB2 2.0.18 base.obj + evaluated macro dump "
        "(anthroforge-v2/first-proof/work/mh_macro_base.npz), aligned to frame 1 "
        "per anthroforge-v2/masculine-base/MASCULINE_BASE.md",
        {
            "alignment": {
                "offset_m": fem_off,
                "residual_cm": fem_res,
                "cross_check": "documented feminine residual p50 3.2 cm / max 6.2 cm "
                               "(MASCULINE_BASE.md) — reproduced by this build",
            },
            "aliases": ["af_body_neutral_v1"],
            "alias_note": "af_body_neutral_v1 is the blueprint §3.1 default body id in "
                          "character records; it denotes this package until a bespoke "
                          "AnthroForge base replaces hm08.",
        },
    )
    (OUT / "makehuman_hm08.json").write_text(json.dumps(fem_rec, indent=2) + "\n", encoding="utf-8")

    masc_rec = body_record(
        "makehuman_hm08_masculine",
        "MakeHuman hm08 — masculine macro (gender 1.0)",
        "makehuman_hm08_masculine.npz",
        "Identical default macro dict with exactly one change: gender 0.5 -> 1.0. "
        "Under male weighting the cupsize/firmness macros are inert.",
        "anthroforge-v2/masculine-base/ (correspondence_masc.npz: pos_neutral_canonical_m, "
        "aligned by that package's own pipeline; frame_offset_m [0.0, 0.00397, 0.81676])",
        {
            "validation": "belly v1 transfer re-derived on this base: navel achieved "
                          "0.12257 m vs anchor 0.12447 m (error -0.19 cm); anchor deviation "
                          "vs feminine base +0.48 cm (work/qa_numbers_masc.json)",
        },
    )
    (OUT / "makehuman_hm08_masculine.json").write_text(json.dumps(masc_rec, indent=2) + "\n", encoding="utf-8")

    # Build multi-mesh base-head-v5 and base-head-v6 packages
    build_head_v5_package()
    build_head_v6_package()
    print("All base packages and records written.")


if __name__ == "__main__":
    main()
