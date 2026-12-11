#!/usr/bin/env python3
"""Kaleaon custom stations (spec S-table rows the family rulers don't
cover): S3 canine-station slab, S8 orbit station, S10 tip height,
S11 head height (both definitions), S12/S13 from the shipped GLB,
S14 growth-ray burial, S15 brow projection, S16 hinge, S18 symmetry,
S19 quantised fold gate. Pure python on the two GLBs."""
import argparse
from collections import defaultdict
import json
import struct
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
CHAR = HERE.parent
CHARS = CHAR.parent
V2 = CHARS.parent
if str(CHARS) not in sys.path:
    sys.path.insert(0, str(CHARS))

from common.verify_head import (  # noqa: E402
    ear_base_len,
    glb_meshes,
    rulers,
    run_verify,
)

DEFAULT_BASE = V2 / "base-head-v5" / "neutral_base_head_v5.glb"
DEFAULT_BUILT = CHAR / "kaleaon_head.glb"
DEFAULT_VECTOR = HERE / "kaleaon_vector.json"
DEFAULT_OUT = CHAR / "work" / "verify_kaleaon.json"
DEFAULT_HEAD_VERIFY_OUT = CHAR / "work" / "head_verify.json"


def W(M, name):
    return M[name][0]


def nose(M):
    return float(W(M, "TissueHead")[:, 1].max())


def eyec(M):
    e = np.vstack([M["Eyeball_L"], M["Eyeball_R"]])
    return e.mean(axis=0)


def slab_depth(M, R):
    tis = W(M, "TissueHead")
    jaw = W(M, "Jaw")
    yc = R["nose"] - 0.295 * R["L"]
    band = np.vstack([tis[np.abs(tis[:, 1] - yc) < 0.02 * R["L"]],
                      jaw[np.abs(jaw[:, 1] - yc) < 0.02 * R["L"]]])
    return float(band[:, 2].max() - R["pal_z"])


def section_at(M, yc):
    tis = W(M, "TissueHead")
    jaw = W(M, "Jaw")
    band = np.vstack([tis[np.abs(tis[:, 1] - yc) < 0.004],
                      jaw[np.abs(jaw[:, 1] - yc) < 0.004]])
    return float(band[:, 0].max() - band[:, 0].min()) if len(band) else None


def ear_tips(M, R):
    res = {}
    tis = W(M, "TissueHead")
    for s in ("L", "R"):
        E = W(M, f"Ear_{s}")
        qb = ear_base_len(E, tis)[0]
        d = np.linalg.norm(E - qb, axis=1)
        tip_tracked = E[int(np.argmax(d))]
        tip_maxz = E[int(np.argmax(E[:, 2]))]
        res[s] = {"tracked_tip": tip_tracked.tolist(),
                  "tracked_height": float((tip_tracked[2] - R["pal_z"]) / R["L"]),
                  "maxz_height": float((tip_maxz[2] - R["pal_z"]) / R["L"])}
    return res


def heights(M, R):
    tis = W(M, "TissueHead")
    jaw = W(M, "Jaw")
    crown = float(tis[:, 2].max())
    return {"palate_to_crown_L": (crown - R["pal_z"]) / R["L"],
            "total_extent_L": float((max(crown, tis[:, 2].max())
                                     - min(jaw[:, 2].min(), tis[:, 2].min()))
                                    / R["L"])}


# --- S14 growth-ray burial + all-285-vertex silhouette containment ----
def ray_burial(M):
    """For each ear:
    1. Cast the growth ray from the quartile base through the tracked tip;
       buried if the mane surface along the ray lies at or beyond the tip
       (- 0.005 tolerance).
    2. Check silhouette containment across all 285 ear vertices via both
       (y, z)-grid silhouette bins and lateral inward rays (+-x) within the
       0.005 peek tolerance.
    Vectorised Moller-Trumbore."""
    MWl, tris = M["ManeShell"][0], M["ManeShell"][1]
    A = MWl[tris[:, 0]]
    B = MWl[tris[:, 1]]
    C = MWl[tris[:, 2]]
    e1 = B - A
    e2 = C - A

    def first_hit(origin, direction, max_t):
        pvec = np.cross(direction, e2)
        det = np.einsum("ij,ij->i", e1, pvec)
        ok = np.abs(det) > 1e-10
        inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
        tvec = origin - A
        u = np.einsum("ij,ij->i", tvec, pvec) * inv
        qvec = np.cross(tvec, e1)
        v = np.einsum("j,ij->i", direction, qvec) * inv
        t = np.einsum("ij,ij->i", e2, qvec) * inv
        hit = ok & (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1 + 1e-6) \
            & (t > 1e-6) & (t <= max_t)
        return float(t[hit].min()) if hit.any() else None

    BIN = 0.02
    grid = defaultdict(float)
    for p in MWl:
        key = (int(np.floor(p[1] / BIN)), int(np.floor(p[2] / BIN)))
        grid[key] = max(grid[key], abs(float(p[0])))

    tis = W(M, "TissueHead")
    res = {}
    for s in ("L", "R"):
        E = W(M, f"Ear_{s}")
        side = 1.0 if E[:, 0].mean() >= 0 else -1.0
        qb = ear_base_len(E, tis)[0]
        d = np.linalg.norm(E - qb, axis=1)
        tip = E[int(np.argmax(d))]
        direction = tip - qb
        dist_tip = float(np.linalg.norm(direction))
        surf = first_hit(qb, direction / dist_tip, dist_tip * 3)

        proud_sil = 0
        proud_lat_ray = 0
        max_peek = 0.0
        lat_dir = np.array([-side, 0.0, 0.0])
        for p in E:
            ky, kz = int(np.floor(p[1] / BIN)), int(np.floor(p[2] / BIN))
            best = max(grid.get((ky + dy, kz + dz), 0.0)
                       for dy in (-1, 0, 1) for dz in (-1, 0, 1))
            peek = abs(float(p[0])) - best
            if peek > max_peek:
                max_peek = peek
            if peek > 0.005:
                proud_sil += 1
            th = first_hit(np.array([side * 2.0, p[1], p[2]]), lat_dir, 10.0)
            mane_x = (2.0 - th) if th is not None else 0.0
            if abs(float(p[0])) > mane_x + 0.005:
                proud_lat_ray += 1

        ray_ok = bool(surf is not None and surf >= dist_tip - 0.005)
        sil_ok = (proud_sil == 0 and proud_lat_ray == 0)
        res[s] = {
            "total_verts": int(len(E)),
            "proud_verts": int(max(proud_sil, proud_lat_ray)),
            "silhouette_proud_verts": int(proud_sil),
            "lateral_ray_proud_verts": int(proud_lat_ray),
            "max_peek": float(max(0.0, max_peek)),
            "silhouette_contained": bool(sil_ok),
            "tip_dist": dist_tip,
            "mane_surface_dist": surf,
            "growth_ray_buried": ray_ok,
            "buried": bool(ray_ok and sil_ok),
        }
    return res


def brow_proj(M, R, ec):
    tis = W(M, "TissueHead")
    ez = ec[2]
    brow = tis[(tis[:, 2] > ez + 0.03 * R["L"]) & (tis[:, 2] < ez + 0.13 * R["L"])
               & (np.abs(tis[:, 0]) < 0.12 * R["L"])]
    bridge = tis[(tis[:, 2] > ez - 0.02 * R["L"]) & (tis[:, 2] < ez + 0.03 * R["L"])
                 & (np.abs(tis[:, 0]) < 0.12 * R["L"])]
    return float(brow[:, 1].max() - bridge[:, 1].max())


def node_trans(path):
    data = Path(path).read_bytes()
    jlen = struct.unpack("<I", data[12:16])[0]
    g = json.loads(data[20:20 + jlen])
    return {n["name"]: n.get("translation", [0, 0, 0])
            for n in g["nodes"] if "mesh" in n}


def symmetry(M, name):
    from scipy.spatial import cKDTree
    V = W(M, name)
    tree = cKDTree(V)
    src = V[V[:, 0] > 0.002]
    mir = src * np.array([-1.0, 1.0, 1.0])
    d, _ = tree.query(mir)
    return {"n": int(len(src)), "max": float(d.max()), "mean": float(d.mean())}


# --- S19 welded fold & vertex bloat gate ------------------------------
def _weld_mesh(V, tris, tol=1e-5):
    q = np.round(V / tol).astype(np.int64)
    uniq, inv = np.unique(q, axis=0, return_inverse=True)
    Vw = np.zeros((len(uniq), 3), dtype=np.float64)
    cnt = np.bincount(inv)
    for ax in range(3):
        Vw[:, ax] = np.bincount(inv, weights=V[:, ax]) / cnt
    Fw = inv[tris]
    keep = ((Fw[:, 0] != Fw[:, 1]) & (Fw[:, 1] != Fw[:, 2])
            & (Fw[:, 2] != Fw[:, 0]))
    return Vw, Fw[keep]


def _detect_lipcage_verts(Fw):
    ef = defaultdict(list)
    adj = defaultdict(set)
    for fi, (a, b, c) in enumerate(Fw):
        for u, v in ((a, b), (b, c), (c, a)):
            ef[(min(int(u), int(v)), max(int(u), int(v)))].append(fi)
            adj[int(u)].add(int(v))
            adj[int(v)].add(int(u))
    bnd = defaultdict(list)
    for (u, v), fs in ef.items():
        if len(fs) == 1:
            bnd[u].append(v)
            bnd[v].append(u)
    seen, loops = set(), []
    for s in sorted(bnd):
        if s in seen:
            continue
        lp = [s]
        seen.add(s)
        prev, cur = -1, s
        while True:
            nxt = [x for x in bnd[cur] if x != prev]
            if not nxt:
                break
            w = nxt[0]
            if w == s or w in seen:
                break
            lp.append(w)
            seen.add(w)
            prev, cur = cur, w
        loops.append(lp)
    if not loops:
        return set()
    loops.sort(key=len, reverse=True)
    lp = loops[0]
    n_lp = len(lp)
    if n_lp < 95:
        return set()
    cands = []
    for i in range(n_lp):
        arc = [lp[(i + k) % n_lp] for k in range(81)]
        if len(adj[arc[0]]) <= 3 and len(adj[arc[-1]]) <= 3:
            d4 = sum(1 for v in arc[1:-1] if len(adj[v]) == 4)
            if d4 >= 70:
                cands.append((d4, i, arc))
    if not cands:
        return set()
    cands.sort(reverse=True)
    _, i0, row0 = cands[0]
    left_col = [lp[(i0 - k) % n_lp] for k in range(5)]
    right_col = [lp[(i0 + 80 + k) % n_lp] for k in range(5)]
    rows = [row0]
    used = set(row0)
    for r in range(1, 5):
        pr = rows[-1]
        cr = [None] * 81
        cr[0] = left_col[r]
        cr[80] = right_col[r]
        used.add(cr[0])
        used.add(cr[80])
        for c in range(1, 80):
            com = (adj[pr[c]] & adj[cr[c - 1]]) - used
            if not com:
                return set()
            v = (next(iter(com)) if len(com) == 1
                 else min(com, key=lambda x: len(adj[x])))
            cr[c] = v
            used.add(v)
        rows.append(cr)
    return {v for r in rows for v in r}
def fold_gate(M, name, R):
    V, tris = M[name][0], M[name][1]
    Vw, Fw = _weld_mesh(V, tris)
    cset = (_detect_lipcage_verts(Fw)
            if name in ("TissueHead", "Jaw") else set())
    cage_face = np.array([all(int(v) in cset for v in t) for t in Fw],
                         dtype=bool)
    A, B, C = Vw[Fw[:, 0]], Vw[Fw[:, 1]], Vw[Fw[:, 2]]
    n1 = np.cross(B - A, C - A)
    nrm = np.linalg.norm(n1, axis=1)
    n1 = n1 / np.maximum(nrm, 1e-12)[:, None]
    edge = defaultdict(list)
    for fi, t in enumerate(Fw):
        for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            edge[(min(int(a), int(b)), max(int(a), int(b)))].append(fi)
    non_manifold = sum(1 for fl in edge.values() if len(fl) > 2)
    all_dots, ext_dots, cage_dots = [], [], []
    for fl in edge.values():
        if len(fl) == 2 and nrm[fl[0]] > 1e-10 and nrm[fl[1]] > 1e-10:
            d = float(n1[fl[0]] @ n1[fl[1]])
            all_dots.append(d)
            if cage_face[fl[0]] or cage_face[fl[1]]:
                cage_dots.append(d)
            else:
                ext_dots.append(d)
    all_a = np.array(all_dots) if all_dots else np.array([1.0])
    ext_a = np.array(ext_dots) if ext_dots else np.array([1.0])
    cage_a = np.array(cage_dots) if cage_dots else np.array([])
    ext_min = float(ext_a.min()) if len(ext_dots) else None
    ext_below = int((ext_a < 0.01).sum()) if len(ext_dots) else 0
    return {
        "raw_vertices": int(len(V)),
        "welded_vertices": int(len(Vw)),
        "vertex_bloat_ratio": float(len(V) / max(len(Vw), 1)),
        "non_manifold_edges": int(non_manifold),
        "exterior_pairs": int(len(ext_dots)),
        "exterior_min_dot": ext_min,
        "exterior_below_0.01": ext_below,
        "cage_pairs": int(len(cage_dots)),
        "cage_below_0.01": int((cage_a < 0.01).sum()) if len(cage_dots) else 0,
        "min_all": float(all_a.min()),
        "min_exterior": ext_min,
        "n_below_0.01_all": int((all_a < 0.01).sum()),
        "n_below_0.01_exterior": ext_below,
    }


def bloat_summary(M):
    tot_raw = sum(len(v[0]) for v in M.values())
    tot_weld = sum(len(_weld_mesh(v[0], v[1])[0]) for v in M.values())
    return {
        "raw_vertices": int(tot_raw),
        "welded_vertices": int(tot_weld),
        "vertex_bloat_ratio": float(tot_raw / max(tot_weld, 1)),
    }


def verify_kaleaon(base=DEFAULT_BASE, built=DEFAULT_BUILT,
                   vector=DEFAULT_VECTOR, out=DEFAULT_OUT,
                   head_verify_out=DEFAULT_HEAD_VERIFY_OUT):
    run_verify(base, built, vector, head_verify_out)

    Mb = glb_meshes(base)
    Mk = glb_meshes(built)
    Rb = rulers(Mb)
    Rk = rulers(Mk)
    res = {}

    Cb = {n: Mb[n][0] for n in ("Eyeball_L", "Eyeball_R")}
    Ck = {n: Mk[n][0] for n in ("Eyeball_L", "Eyeball_R")}
    ecb, eck = eyec(Cb), eyec(Ck)
    Rb["nose"] = nose(Mb)
    Rk["nose"] = nose(Mk)
    Lb = Rb["L"]
    Lk = Rk["L"]
    res["L"] = {"base": Lb, "built": Lk}

    # --- S3 canine-station muzzle depth (slab at the canine band) -------
    res["S3_canine_slab"] = {"base": slab_depth(Mb, Rb),
                             "built": slab_depth(Mk, Rk)}

    # --- S2 canine-station muzzle width ---------------------------------
    res["S2_canine_section"] = {
        "base": section_at(Mb, Rb["nose"] - 0.295 * Lb),
        "built": section_at(Mk, Rk["nose"] - 0.295 * Lk)}

    # --- S8 orbit station u = (nose - eye_y)/L ---------------------------
    res["S8_orbit_station_u"] = {
        "base": (Rb["nose"] - ecb[1]) / Lb,
        "built": (Rk["nose"] - eck[1]) / Lk}

    # --- S10 ear tip height (above palate, built-L units) ----------------
    res["S10_ear_tip_height"] = {"base": ear_tips(Mb, Rb),
                                 "built": ear_tips(Mk, Rk)}

    # --- S11 head height: palate->crown and total extent -----------------
    res["S11_head_height"] = {"base": heights(Mb, Rb),
                              "built": heights(Mk, Rk)}

    # --- S12/S13 from the shipped mane -----------------------------------
    MW = W(Mk, "ManeShell")
    H_abs = float(W(Mk, "TissueHead")[:, 2].max()) - Rk["pal_z"]
    zmax_i = int(np.argmax(np.abs(MW[:, 0])))
    crown_band = MW[MW[:, 2] > Rk["pal_z"] + 0.85 * H_abs]
    res["S12_S13_mane"] = {
        "width_L": float((MW[:, 0].max() - MW[:, 0].min()) / Lk),
        "z_at_max_frac": float((MW[zmax_i, 2] - Rk["pal_z"]) / H_abs),
        "crown_width_L": float((crown_band[:, 0].max() - crown_band[:, 0].min()) / Lk),
    }

    # --- S14 growth-ray burial -------------------------------------------
    res["S14_growth_ray"] = ray_burial(Mk)

    # --- S15 brow projection ----------------------------------------------
    res["S15_brow_projection"] = {"base": brow_proj(Mb, Rb, ecb),
                                  "built": brow_proj(Mk, Rk, eck)}

    # --- S16 hinge (GLB node translations) --------------------------------
    ntb, ntk = node_trans(base), node_trans(built)
    res["S16_hinge_nodes"] = {"base_TeethLower": ntb["TeethLower"],
                              "built_TeethLower": ntk["TeethLower"],
                              "built_Jaw": ntk["Jaw"],
                              "built_Tongue": ntk["Tongue"]}

    # --- S18 symmetry (mirrored nearest-vertex) ---------------------------
    res["S18_symmetry"] = {n: symmetry(Mk, n)
                           for n in ("TissueHead", "Jaw", "ManeShell")}

    # --- S19 welded fold & vertex bloat gate ------------------------------
    res["S19_fold_gate"] = {
        "base": {n: fold_gate(Mb, n, Rb) for n in ("TissueHead", "Jaw")},
        "built": {n: fold_gate(Mk, n, Rk)
                  for n in ("TissueHead", "Jaw", "ManeShell")},
    }
    res["vertex_bloat"] = {"base": bloat_summary(Mb), "built": bloat_summary(Mk)}

    print(json.dumps(res, indent=1, default=str))
    if out is not None:
        out_path = Path(out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(res, indent=1, default=str))
    print("KALEAON VERIFY DONE")
    return res


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=str(DEFAULT_BASE))
    ap.add_argument("--built", default=str(DEFAULT_BUILT))
    ap.add_argument("--vector", default=str(DEFAULT_VECTOR))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--head-verify-out", default=str(DEFAULT_HEAD_VERIFY_OUT))
    A = ap.parse_args(argv)
    return verify_kaleaon(
        base=A.base,
        built=A.built,
        vector=A.vector,
        out=A.out,
        head_verify_out=A.head_verify_out,
    )


if __name__ == "__main__":
    main()
