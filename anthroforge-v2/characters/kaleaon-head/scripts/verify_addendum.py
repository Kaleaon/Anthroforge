#!/usr/bin/env python3
"""Addendum measures: S2 station migration, S15 profile brow
projection, S18 base comparison, S19 offender locations.
Pure python on the GLBs."""
import importlib.util
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

CHAR = Path(__file__).resolve().parent.parent
_V2 = CHAR.parent.parent
BASE = str(_V2 / "base-head-v5" / "neutral_base_head_v5.glb")
BUILT = str(CHAR / "kaleaon_head.glb")
sys.argv = ["verify_head.py",
            "--base", BASE,
            "--built", BUILT,
            "--vector", str(CHAR / "scripts" / "kaleaon_vector.json"),
            "--out", str(CHAR / "work" / "head_verify.json")]
VHP = _V2 / "characters" / "pyn" / "scripts" / "verify_head.py"
spec = importlib.util.spec_from_file_location("vh", VHP)
vh = importlib.util.module_from_spec(spec)
import io, contextlib
with contextlib.redirect_stdout(io.StringIO()):
    spec.loader.exec_module(vh)

Mb = vh.glb_meshes(BASE)
Mk = vh.glb_meshes(BUILT)
Rb = vh.rulers(Mb)
Rk = vh.rulers(Mk)
out = {}


def W(M, n):
    return M[n][0]


# --- S2 station migration ---------------------------------------------
def section(M, yc, half=0.004):
    tis = W(M, "TissueHead")
    jaw = W(M, "Jaw")
    band = np.vstack([tis[np.abs(tis[:, 1] - yc) < half],
                      jaw[np.abs(jaw[:, 1] - yc) < half]])
    return float(band[:, 0].max() - band[:, 0].min()) if len(band) else None

nose_b = float(W(Mb, "TissueHead")[:, 1].max())
nose_k = float(W(Mk, "TissueHead")[:, 1].max())
out["S2_migration"] = {
    "base_at_own_station": section(Mb, nose_b - 0.295 * Rb["L"]),
    "built_at_own_station": section(Mk, nose_k - 0.295 * Rk["L"]),
    "built_at_base_absolute_station": section(Mk, nose_b - 0.295 * Rb["L"]),
    "base_at_built_absolute_station": section(Mb, nose_k - 0.295 * Rk["L"]),
}

# --- S15 profile brow projection ---------------------------------------
def brow_profile(M, R):
    tis = W(M, "TissueHead")
    ec = np.array(R["eye_centre"])
    ez = ec[2]
    prof = tis[np.abs(tis[:, 0]) < 0.03]
    bins = {}
    for z0 in np.arange(-0.30, 0.45, 0.01):
        row = prof[np.abs(prof[:, 2] - z0) < 0.005]
        if len(row):
            bins[round(float(z0), 2)] = float(row[:, 1].max())

    def yprof(z):
        ks = sorted(bins)
        return float(np.interp(z, ks, [bins[k] for k in ks]))

    z_stop, z_nose = ez - 0.01, ez - 0.09
    y_stop, y_nose = yprof(z_stop), yprof(z_nose)
    worst = 0.0
    for z in np.arange(ez + 0.03, ez + 0.115, 0.005):
        line = y_stop + (y_nose - y_stop) * (z - z_stop) / (z_nose - z_stop)
        worst = max(worst, yprof(z) - line)
    return worst

out["S15_profile"] = {"base": brow_profile(Mb, Rb), "built": brow_profile(Mk, Rk)}

# --- S18 base comparison -------------------------------------------------
def symmetry(M, name):
    V = W(M, name)
    tree = cKDTree(V)
    src = V[V[:, 0] > 0.002]
    d, _ = tree.query(src * np.array([-1.0, 1.0, 1.0]))
    i = int(np.argmax(d))
    return {"max": float(d.max()), "mean": float(d.mean()),
            "worst_at": src[i].tolist()}

out["S18_base"] = {n: symmetry(Mb, n) for n in ("TissueHead", "Jaw")}
out["S18_built_worst"] = {n: symmetry(Mk, n) for n in ("TissueHead", "Jaw")}

# --- S19 offender locations (welded exterior) --------------------------
def offenders(M, name, R):
    V, tris = M[name][0], M[name][1]
    q = np.round(V / 1e-5).astype(np.int64)
    uniq, inv = np.unique(q, axis=0, return_inverse=True)
    Vw = np.zeros((len(uniq), 3), dtype=np.float64)
    cnt = np.bincount(inv)
    for ax in range(3):
        Vw[:, ax] = np.bincount(inv, weights=V[:, ax]) / cnt
    Fw = inv[tris]
    Fw = Fw[(Fw[:, 0] != Fw[:, 1]) & (Fw[:, 1] != Fw[:, 2])
            & (Fw[:, 2] != Fw[:, 0])]
    # Detect topological LipCage strip on TissueHead/Jaw
    ef = defaultdict(list)
    adj = defaultdict(set)
    for fi, (a, b, c) in enumerate(Fw):
        for u, v in ((a, b), (b, c), (c, a)):
            ef[(min(int(u), int(v)), max(int(u), int(v)))].append(fi)
            adj[int(u)].add(int(v))
            adj[int(v)].add(int(u))
    cset = set()
    if name in ("TissueHead", "Jaw"):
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
        if loops:
            loops.sort(key=len, reverse=True)
            lp = loops[0]
            n_lp = len(lp)
            if n_lp >= 95:
                cands = []
                for i in range(n_lp):
                    arc = [lp[(i + k) % n_lp] for k in range(81)]
                    if len(adj[arc[0]]) <= 3 and len(adj[arc[-1]]) <= 3:
                        d4 = sum(1 for v in arc[1:-1] if len(adj[v]) == 4)
                        if d4 >= 70:
                            cands.append((d4, i, arc))
                if cands:
                    cands.sort(reverse=True)
                    _, i0, row0 = cands[0]
                    lc = [lp[(i0 - k) % n_lp] for k in range(5)]
                    rc = [lp[(i0 + 80 + k) % n_lp] for k in range(5)]
                    rows, used = [row0], set(row0)
                    ok_rows = True
                    for r in range(1, 5):
                        pr, cr = rows[-1], [None] * 81
                        cr[0], cr[80] = lc[r], rc[r]
                        used.update((cr[0], cr[80]))
                        for c in range(1, 80):
                            com = (adj[pr[c]] & adj[cr[c - 1]]) - used
                            if not com:
                                ok_rows = False
                                break
                            v = (next(iter(com)) if len(com) == 1
                                 else min(com, key=lambda x: len(adj[x])))
                            cr[c] = v
                            used.add(v)
                        if not ok_rows:
                            break
                        rows.append(cr)
                    if ok_rows:
                        cset = {v for r in rows for v in r}
    cface = [all(int(v) in cset for v in t) for t in Fw]
    A, B, C = Vw[Fw[:, 0]], Vw[Fw[:, 1]], Vw[Fw[:, 2]]
    n1 = np.cross(B - A, C - A)
    n1 = n1 / np.maximum(np.linalg.norm(n1, axis=1), 1e-12)[:, None]
    cents = (A + B + C) / 3
    res = []
    for fl in ef.values():
        if len(fl) == 2 and not (cface[fl[0]] or cface[fl[1]]):
            d = float(n1[fl[0]] @ n1[fl[1]])
            if d < 0.01:
                c = cents[fl].mean(axis=0)
                res.append({"dot": d, "centroid": c.tolist(),
                            "in_lipcage": False})
    return res

out["S19_offenders"] = {
    "base": {n: offenders(Mb, n, Rb) for n in ("TissueHead", "Jaw")},
    "built": {n: offenders(Mk, n, Rk)
              for n in ("TissueHead", "Jaw", "ManeShell")},
}
print(json.dumps(out, indent=1, default=str))
(CHAR / "work" / "verify_addendum.json").write_text(
    json.dumps(out, indent=1, default=str))
print("ADDENDUM DONE")
