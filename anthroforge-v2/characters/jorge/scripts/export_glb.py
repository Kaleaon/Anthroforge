#!/usr/bin/env python3
"""Export Jorge's composed body as an unrigged static-bake GLB.

Geometry: MPFB macro base (body verts) + the four shipped
quantised component targets parsed back from disk (muscle +
chest.width + tissue.jorge + belly terminal x0.60), uniformly
scaled by the record export factor x1.39. NO rig, NO skin, NO
morphs, NO head, NO fur -- a body-shape bake for numeric/visual
shape work (Joe, Nov 16, 2026).

Axis mapping: canonical Frame 1 (x lateral, y depth, z height) -> glTF
(x, height, depth); Frame 1 already carries one odd axis permutation
from base.obj without reversing mh_tris, so this second odd swap
restores outward right-handed winding WITHOUT reversing face indices,
and smooth outward normals are recomputed from the exported geometry.
"""
import sys
from pathlib import Path

import numpy as np

V2 = Path(__file__).resolve().parents[3]
WS = V2.parent
APP = WS / "anthroforge-app"
for _p in (V2 / "hyper/scripts", APP):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
from core.geometry import write_glb  # noqa: E402
from hyper_common import BODY_END, load_base, load_macro, load_target  # noqa: E402

OUT = Path(__file__).resolve().parents[1]
TG = OUT / "targets"
SCALE = 1.39

V, F, Fb = load_base()
Vm = load_macro(V)
# Full triangulation from the correspondence file (the same face
# set the build's fold repair used, 26,756 body faces). NOTE:
# hyper_common's Fb keeps only the first triangle of each base.obj
# quad (13,378) -- fine for the fold gate's consistent subset, but
# the exported mesh must be complete.
_corr = np.load(V2 / "first-proof/work/correspondence.npz")
_tris = _corr["mh_tris"].astype(np.int64)
Fb = _tris[np.all(_tris < BODY_END, axis=1)]
print(f"export faces: {len(Fb)} (full triangulation)")
delta = sum(load_target(TG / n) for n in (
    "body.muscle.target", "body.chest.width.target",
    "body.tissue.jorge.target",
    "body.belly.protrusion_terminal_v51.target"))

pos = (Vm[:BODY_END] + delta[:BODY_END]) * SCALE
faces = Fb.copy()                                 # preserve outward winding after axis swap
gltf_pos = pos[:, [0, 2, 1]].astype(np.float32)   # (x, height, depth)

# smooth vertex normals from the exported geometry
n = np.zeros_like(gltf_pos, dtype=np.float64)
p = gltf_pos.astype(np.float64)
fn = np.cross(p[faces[:, 1]] - p[faces[:, 0]],
              p[faces[:, 2]] - p[faces[:, 0]])
for c in range(3):
    np.add.at(n, faces[:, c], fn)
ln = np.linalg.norm(n, axis=1)
n = (n / np.maximum(ln, 1e-30)[:, None]).astype(np.float32)

out = OUT / "jorge_body.glb"
write_glb(
    out,
    pos,
    faces,
    normals=n,
    material={
        "name": "body (unrigged static bake)",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.62, 0.58, 0.55, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.9,
        },
        "doubleSided": False,
    },
    node_name="jorge_body — unrigged static bake, export x1.39",
    mesh_name="jorge_body",
    generator="anthroforge jorge export_glb.py",
)
total = out.stat().st_size
ext = gltf_pos.max(axis=0) - gltf_pos.min(axis=0)
print(f"wrote {out} ({total} bytes): {len(pos)} verts, "
      f"{len(faces)} tris; bbox W {ext[0]:.3f} x H {ext[1]:.3f} x "
      f"D {ext[2]:.3f} m at export scale x{SCALE}")
