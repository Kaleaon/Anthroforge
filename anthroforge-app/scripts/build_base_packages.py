#!/usr/bin/env python3
"""Build the app's hm08 base geometry packages (run once; re-run only
if the source packages change).

Outputs, under ``library/bases/``:

- ``makehuman_hm08.npz`` — the default-macro hm08 base (MPFB defaults:
  gender 0.5) the whole proof lineage (belly v1-v5.2, bara proof,
  definition, coupling validation) was validated on.
- ``makehuman_hm08_masculine.npz`` — the gender-1.0 variant from
  ``anthroforge-v2/masculine-base/``.
- ``<id>.json`` base records describing frame, counts and provenance.

Frame discipline (MASCULINE_BASE.md): everything is stored in
**frame 1** — base.obj canonical, ``(x, z_obj, y_obj) x 0.1 m``, z-up
centred. The MPFB evaluated dumps are grounded (z 0..height); they are
aligned into frame 1 with the documented offset method (x/y: median of
grounded-raw over body rows; z: grounded z-min - raw body z-min;
aligned = grounded - offset). Residual after alignment must reproduce
the documented cross-check (feminine p50 ~3.2 cm / max ~6.2 cm of pure
macro deformation) or the script fails loudly.

Vertex order is base.obj body order throughout (13,380 body verts sliced
from the 19,158-vert source mesh; all 153 MakeHuman helper islands above
BODY_END are stripped). Positions are stored float64 on purpose: the belly
lineage's thinnest fold-gate margin is a face whose normal dot at +1 is
+0.0018 (GRAVITY_V5.md) — float32 storage rounding flips its sign. Faces
are the 26,756 body triangles from ``mh_tris`` (filtered below BODY_END
from the 36,972-triangle correspondence mesh); ``source_verts: 19158``
records the full MPFB ``.target`` index bound.
"""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from pathlib import Path

import numpy as np

APP = Path(__file__).resolve().parent.parent
WS = APP.parent
sys.path.insert(0, str(APP))

from core.bases import BaseRegistry  # noqa: E402
from core.geometry import export_positions, signed_volume  # noqa: E402
OUT = APP / "library" / "bases"
MPFB_ZIP = WS / "stick-figure-avatar" / "photoreal" / "tools" / "mpfb2.zip"
UV_SOURCE_NPZ = OUT / "mpfb_hm08_uv_source.npz"
FP_WORK = WS / "anthroforge-v2" / "first-proof" / "work"
MASC = WS / "anthroforge-v2" / "masculine-base"

BODY_END = 13380
SOURCE_VERTS = 19158
BODY_TRIS = 26756
DM_M = 0.1

# Unified region vocabulary (APP_BLUEPRINT §9.5 + MARKINGS.md §3).
REGION_NAMES: tuple[str, ...] = (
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
    mat = np.zeros((n_verts, len(REGION_NAMES)), dtype=bool)
    for col, name in enumerate(REGION_NAMES):
        m = raw_masks[name]
        # Enforce exact bilateral symmetry across mirror_partners
        m = m | m[mirror_partners]
        mat[:, col] = m
    return np.array(REGION_NAMES, dtype="<U24"), mat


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


def align_grounded(grounded: np.ndarray, raw: np.ndarray) -> tuple[np.ndarray, np.ndarray, dict]:
    """Align a grounded evaluated dump into frame 1 (MASCULINE_BASE.md
    method). Returns (aligned_full_array, offset, residual_stats)."""
    body_raw = raw[: len(grounded)]
    off_xy = np.median(grounded - body_raw, axis=0)[:2]
    off_z = grounded[:, 2].min() - body_raw[:, 2].min()
    offset = np.array([off_xy[0], off_xy[1], off_z])
    aligned_body = grounded - offset
    resid = np.linalg.norm(aligned_body - body_raw, axis=1)
    full = raw.copy()
    full[: len(grounded)] = aligned_body
    stats = {
        "p50_cm": float(np.percentile(resid, 50) * 100),
        "p95_cm": float(np.percentile(resid, 95) * 100),
        "max_cm": float(resid.max() * 100),
    }
    return full, offset, stats


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--verify-existing", action="store_true",
                    help="verify shipped library/bases/*.npz packages without rewriting")
    ap.add_argument("--base-obj", type=Path, default=None,
                    help="Optional explicit path to MPFB2 base.obj")
    ap.add_argument("--save-uv-source", action="store_true",
                    help="Write library/bases/mpfb_hm08_uv_source.npz cache")
    args = ap.parse_args()
    if args.verify_existing:
        verify_existing_packages()
        return

    OUT.mkdir(parents=True, exist_ok=True)
    raw_pos, obj_data = load_base_obj(args.base_obj)
    if args.save_uv_source:
        np.savez_compressed(UV_SOURCE_NPZ, **obj_data)
        print("wrote UV source cache:", UV_SOURCE_NPZ)

    with np.load(FP_WORK / "correspondence.npz") as corr:
        tris_all = corr["mh_tris"].astype(np.int32)
        navel_fem = int(corr["navel_mh"])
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
    )

    # ---- masculine (gender 1.0) ------------------------------------------
    with np.load(MASC / "work" / "correspondence_masc.npz") as corrm:
        masc_pos = corrm["pos_neutral_canonical_m"].astype(np.float64)
        masc_tris_all = corrm["mh_tris"].astype(np.int32)
        navel_masc = int(corrm["navel_mh"])
    assert masc_pos.shape == (SOURCE_VERTS, 3), masc_pos.shape
    masc_body = masc_pos[:BODY_END].astype(np.float64)
    masc_tris = masc_tris_all[(masc_tris_all < BODY_END).all(axis=1)]
    assert masc_tris.shape == (BODY_TRIS, 3), masc_tris.shape
    assert np.array_equal(masc_tris, tris)
    verify_body_shell_volume("makehuman_hm08_masculine", masc_body, masc_tris)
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
    )
    print("masculine package written (pre-aligned by its own pipeline)")

    region_counts = {
        str(nm): int(fem_regions[:, idx].sum())
        for idx, nm in enumerate(region_names)
    }

    # ---- base records ------------------------------------------------------
    def record(base_id: str, label: str, package: str, macro_note: str,
               source: str, extra: dict) -> dict:
        return {
            "format": "anthroforge.base",
            "version": 1,
            "id": base_id,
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
            },
            "uv": uv_stats,
            "regions": {
                "vocabulary": list(REGION_NAMES),
                "vertex_counts": region_counts,
            },
            "macro": macro_note,
            "provenance": {"source": source, "licence": "CC0 (MakeHuman system assets via MPFB2)"},
            **extra,
        }

    fem_rec = record(
        "makehuman_hm08", "MakeHuman hm08 — default macro (gender 0.5)",
        "makehuman_hm08.npz",
        "MPFB get_default_macro_info_dict(): gender 0.5, age/muscle/weight/"
        "proportions/height/cupsize/firmness 0.5, race thirds. The base every "
        "v1-v5.2 belly, bara, definition and coupling proof was validated on.",
        "MPFB2 2.0.18 base.obj + evaluated macro dump "
        "(anthroforge-v2/first-proof/work/mh_macro_base.npz), aligned to frame 1 "
        "per anthroforge-v2/masculine-base/MASCULINE_BASE.md",
        {"alignment": {"offset_m": [float(x) for x in fem_off],
                       "residual_cm": fem_res,
                       "cross_check": "documented feminine residual p50 3.2 cm / max 6.2 cm "
                                      "(MASCULINE_BASE.md) — reproduced by this build"},
         "aliases": ["af_body_neutral_v1"],
         "alias_note": "af_body_neutral_v1 is the blueprint §3.1 default body id in "
                       "character records; it denotes this package until a bespoke "
                       "AnthroForge base replaces hm08."},
    )
    (OUT / "makehuman_hm08.json").write_text(json.dumps(fem_rec, indent=2) + "\n")

    masc_rec = record(
        "makehuman_hm08_masculine", "MakeHuman hm08 — masculine macro (gender 1.0)",
        "makehuman_hm08_masculine.npz",
        "Identical default macro dict with exactly one change: gender 0.5 -> 1.0. "
        "Under male weighting the cupsize/firmness macros are inert.",
        "anthroforge-v2/masculine-base/ (correspondence_masc.npz: pos_neutral_canonical_m, "
        "aligned by that package's own pipeline; frame_offset_m "
        "[0.0, 0.00397, 0.81676])",
        {"validation": "belly v1 transfer re-derived on this base: navel achieved "
                       "0.12257 m vs anchor 0.12447 m (error -0.19 cm); anchor deviation "
                       "vs feminine base +0.48 cm (work/qa_numbers_masc.json)"},
    )
    (OUT / "makehuman_hm08_masculine.json").write_text(json.dumps(masc_rec, indent=2) + "\n")
    print("base records written")


if __name__ == "__main__":
    main()
