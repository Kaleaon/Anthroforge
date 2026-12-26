import sys
from pathlib import Path
import numpy as np

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from render_common import render  # noqa: E402

d = np.load("/home/hatch/workspace/anthroforge-v2/autoskin-prototype/work/bust_meshes.npz")
print("keys:", list(d.keys()))
v = d["OrcBust_LP_Main_0_v"]
for ax, name in enumerate("XYZ"):
    h, edges = np.histogram(v[:, ax], bins=10)
    print(name, " ".join(f"{e:.2f}:{c}" for e, c in zip(edges[:-1], h)))

objs = []
for k in d.keys():
    if k.endswith("_v"):
        objs.append((d[k], d[k[:-2] + "_f"]))
# views: az=180 -> looking from -Y (front, face side). up=+Z
render(objs, "/home/hatch/workspace/anthroforge-v2/autoskin-prototype/work/rest_front.png", 180, 5, "front (from -Y)", verbose=True)
render(objs, "/home/hatch/workspace/anthroforge-v2/autoskin-prototype/work/rest_side.png", 90, 5, "side (from +X)", verbose=True)
render(objs, "/home/hatch/workspace/anthroforge-v2/autoskin-prototype/work/rest_back.png", 0, 5, "back (from +Y)", verbose=True)
render(objs, "/home/hatch/workspace/anthroforge-v2/autoskin-prototype/work/rest_top.png", 180, 80, "top", verbose=True)
