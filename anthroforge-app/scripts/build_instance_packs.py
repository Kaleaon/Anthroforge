#!/usr/bin/env python3
"""Build canonical-precision instance packs into library/instances/.

The shipped .target files round deltas to 0.1 mm (3 decimals, dm).
That rounding is fine for MPFB interchange but it moves the belly
lineage's thinnest fold-gate face across zero (canonical min dot
+0.0018 at +1; the rounded field reads -0.0003 — one graze, not a
fold). The app therefore carries its geometry as float64 packs
extracted from the proofs' own canonical work arrays, and the slider
records point at them via the instance's ``arrays`` form (the .target
stays recorded as the interchange form).

Every pack is verified here on the app base package: 0 flipped body
faces at +1, or the script fails. Sources:
- first-proof/work/belly_v51.npz (lin / sag / gamma) + belly_v52.npz
  (contact combined) for body.belly.protrusion;
- bara-proof/work/bara_fields.npz for the body.build.* components
  (the combined strongman pack is their sum);
- bara-proof/work/definition_fields.npz for body.definition.*;
- bara-proof/work/neck_forearm_fields.npz for neck/forearm.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

APP = Path(__file__).resolve().parent.parent
WS = APP.parent
sys.path.insert(0, str(APP))

from core.bases import BaseRegistry  # noqa: E402
from core.geometry import count_flips, face_normals, parse_target  # noqa: E402

FPW = WS / "anthroforge-v2" / "first-proof" / "work"
BPW = WS / "anthroforge-v2" / "bara-proof" / "work"
HYPER = WS / "anthroforge-v2" / "hyper"
OUT = APP / "library" / "instances"
SLIDERS = APP / "library" / "sliders"
REL = "anthroforge-app/library/instances"


def _body_edges(body_tris: np.ndarray) -> np.ndarray:
    u = np.minimum(body_tris[:, [0, 1, 2]], body_tris[:, [1, 2, 0]])
    v = np.maximum(body_tris[:, [0, 1, 2]], body_tris[:, [1, 2, 0]])
    return np.unique(np.stack([u.ravel(), v.ravel()], axis=1), axis=0)


def _repair_increment(
    base_positions: np.ndarray,
    body_tris: np.ndarray,
    edges: np.ndarray,
    base_delta: np.ndarray,
    inc_delta: np.ndarray,
    *,
    margin: float = 0.01,
) -> np.ndarray:
    """Attenuate ``inc_delta`` where any of the 26,756 body triangles
    dips below ``margin`` in normalised face-normal dot product."""
    nb = face_normals(base_positions, body_tris)
    inc = inc_delta.astype(np.float64, copy=True)
    n_verts = len(base_positions)
    for _ in range(600):
        nn = face_normals(base_positions + base_delta + inc, body_tris)
        dots = np.einsum("ij,ij->i", nb, nn)
        weak = np.where(dots < margin)[0]
        if len(weak) == 0:
            return inc
        badv = np.unique(body_tris[weak].ravel())
        if np.abs(inc[badv]).max() < 1e-12:
            return inc
        nbr = np.unique(edges[np.isin(edges[:, 0], badv) | np.isin(edges[:, 1], badv)].ravel())
        att = np.ones(n_verts, dtype=np.float64)
        att[badv] *= 0.90
        att[np.setdiff1d(nbr, badv)] *= 0.97
        inc = inc * att[:, None]
    raise SystemExit("hyper fold repair did not converge on makehuman_hm08")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    base = BaseRegistry(APP / "library" / "bases").load("makehuman_hm08")
    n_verts = base.n_verts
    mask = base.body_face_mask
    body_tris = base.triangles[mask]
    edges = _body_edges(body_tris)

    def check(name: str, field: np.ndarray) -> None:
        assert field.shape == (n_verts, 3), (name, field.shape, n_verts)
        flips = count_flips(base.positions, base.positions + field,
                            base.triangles, mask)
        status = "ok" if flips == 0 else "FAIL"
        print(f"{status}  {name}: flips = {flips}")
        if flips:
            raise SystemExit(f"instance pack {name} fails the fold gate")

    def pack(slider_id: str, **arrays: np.ndarray) -> str:
        for arr_name, arr in arrays.items():
            assert arr.shape == (n_verts, 3), (slider_id, arr_name, arr.shape, n_verts)
        fname = f"{slider_id}__makehuman_hm08.npz"
        np.savez_compressed(OUT / fname, **arrays)
        return f"{REL}/{fname}"

    patches: dict[str, dict] = {}

    # ---- belly: lin + sag + hyper2 (+ contact variant keys) -------------
    with np.load(FPW / "belly_v51.npz") as v51, np.load(FPW / "belly_v52.npz") as v52:
        lin = v51["lin_v51_canonical_m"][:n_verts].astype(np.float64)
        sag = v51["sag_v5_canonical_m"][:n_verts].astype(np.float64)
        gamma = float(v51["gamma"])
        contact_v52 = v52["contact_canonical_m"][:n_verts].astype(np.float64)
        contact_lin = v52["delta_v52_canonical_m"][:n_verts].astype(np.float64) - sag
    d1 = lin + sag

    hyper2_raw = parse_target(HYPER / "body.belly.protrusion.hyper2.target", base.n_verts, source_verts=base.source_n_verts)
    ch15_raw = parse_target(HYPER / "body.belly.protrusion_contact_hyper15.target", base.n_verts, source_verts=base.source_n_verts)
    ch2_raw = parse_target(HYPER / "body.belly.protrusion_contact_hyper2.target", base.n_verts, source_verts=base.source_n_verts)

    hyper2 = _repair_increment(base.positions, body_tris, edges, d1, hyper2_raw)
    contact_hyper15 = _repair_increment(
        base.positions, body_tris, edges, d1 + 0.5 * hyper2, ch15_raw
    )
    contact_hyper2 = _repair_increment(
        base.positions, body_tris, edges, d1 + hyper2, ch2_raw
    )

    check("body.belly.protrusion (combined @ 1.0)", d1)
    check("body.belly.protrusion (contact @ 1.0)", contact_lin + sag)
    for w in (1.25, 1.5, 1.75, 2.0):
        belly_w = d1 + (w - 1.0) * hyper2
        if w <= 1.5:
            ct_w = contact_v52 + (contact_hyper15 - contact_v52) * ((w - 1.0) / 0.5)
        else:
            ct_w = contact_hyper15 + (contact_hyper2 - contact_hyper15) * ((w - 1.5) / 0.5)
        check(f"body.belly.protrusion (hyper @ {w})", belly_w)
        check(f"body.belly.protrusion (contact @ {w})", belly_w + ct_w)

    rel = pack(
        "body.belly.protrusion",
        linear=lin,
        sag=sag,
        contact_linear=contact_lin,
        hyper2=hyper2,
        contact_v52=contact_v52,
        contact_hyper15=contact_hyper15,
        contact_hyper2=contact_hyper2,
    )
    patches["body.belly.protrusion"] = {
        "pack": rel,
        "linear": "linear",
        "sag": "sag",
        "gamma": gamma,
        "segments": [{"from": 1.0, "to": 2.0, "key": "hyper2"}],
        "variants": {
            "contact": {
                "linear": "contact_linear",
                "contact_keys": [
                    {"key_at": 1.0, "key": "contact_v52"},
                    {"key_at": 1.5, "key": "contact_hyper15"},
                    {"key_at": 2.0, "key": "contact_hyper2"},
                ],
            }
        },
    }

    # ---- bara components + combined -------------------------------------
    with np.load(BPW / "bara_fields.npz") as bf:
        comp_keys = {
            "body.build.muscle": "muscle_core_canonical_m",
            "body.build.chest_width": "chest_width_canonical_m",
            "body.build.tissue_strongman": "tissue_canonical_m",
        }
        combined = np.zeros((n_verts, 3), dtype=np.float64)
        for sid, key in comp_keys.items():
            field = bf[key][:n_verts].astype(np.float64)
            combined = combined + field
            check(sid, field)
            rel = pack(sid, linear=field)
            patches[sid] = {"pack": rel, "linear": "linear"}
    check("body.build.bara_strongman (sum)", combined)
    rel = pack("body.build.bara_strongman", linear=combined)
    patches["body.build.bara_strongman"] = {"pack": rel, "linear": "linear"}

    # ---- definition reliefs ----------------------------------------------
    with np.load(BPW / "definition_fields.npz") as df:
        for sid, key in {
            "body.definition.flat_abs": "body_definition_flat_abs",
            "body.definition.traps_valleys": "body_definition_traps_valleys",
            "body.definition.pecs_crease": "body_definition_pecs_crease",
            "body.definition.back": "body_definition_back",
        }.items():
            field = df[key][:n_verts].astype(np.float64)
            check(sid, field)
            rel = pack(sid, linear=field)
            patches[sid] = {"pack": rel, "linear": "linear"}

    # ---- neck / forearm ----------------------------------------------------
    with np.load(BPW / "neck_forearm_fields.npz") as nf:
        for sid, key in {
            "body.neck.mass": "neck_mass_canonical_m",
            "body.forearm.mass": "forearm_mass_canonical_m",
        }.items():
            field = nf[key][:n_verts].astype(np.float64)
            check(sid, field)
            rel = pack(sid, linear=field)
            patches[sid] = {"pack": rel, "linear": "linear"}

    # ---- patch the records ---------------------------------------------------
    for sid, arrays in patches.items():
        path = SLIDERS / f"{sid}.json"
        rec = json.loads(path.read_text(encoding="utf-8"))
        inst = rec["instances"]["makehuman_hm08"]
        inst["arrays"] = arrays
        if "base_verts" in inst:
            inst["base_verts"] = n_verts
        qa = inst.get("qa")
        if isinstance(qa, dict) and "base_verts" in qa:
            qa["base_verts"] = n_verts
        inst.setdefault("note", "")
        path.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8")
        print("patched", path.name)
    print("instance packs built and verified")


if __name__ == "__main__":
    main()
