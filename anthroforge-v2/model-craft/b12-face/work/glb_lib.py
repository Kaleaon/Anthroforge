import sys as _sys
from pathlib import Path as _Path
import numpy as np

_QA_DIR = _Path(__file__).resolve().parents[3] / "qa-gauntlet"
if str(_QA_DIR) not in _sys.path:
    _sys.path.insert(0, str(_QA_DIR))
from validate_glb import parse_glb as _parse_glb, read_accessor as _read_accessor  # noqa: E402


def load_glb(path):
    return _parse_glb(path)


def acc_data(gltf, bin_chunk, i):
    arr = _read_accessor(gltf, bin_chunk, i)
    return arr.reshape(-1) if gltf["accessors"][i]["type"] == "SCALAR" else arr

def meshes(gltf, bin_chunk):
    out = {}
    for node in gltf["nodes"]:
        if "mesh" not in node: continue
        name = node.get("name", "?")
        prims = []
        for prim in gltf["meshes"][node["mesh"]]["primitives"]:
            pos = acc_data(gltf, bin_chunk, prim["attributes"]["POSITION"]).astype(np.float64)
            idx = acc_data(gltf, bin_chunk, prim["indices"]).astype(np.int64).reshape(-1, 3)
            prims.append((pos, idx))
        out[name] = prims
    return out

def edge_set(idx):
    e = set()
    for t in idx:
        for a, b in ((0,1),(1,2),(2,0)):
            e.add((min(t[a],t[b]), max(t[a],t[b])))
    return e
