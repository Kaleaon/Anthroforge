"""Remap fur_cards_lod0.glb onto fur_atlas_2048.png (single image/texture/
material; TEXCOORD_0 rewritten into the DENSE/SPARSE usable rects).
Loads the saved atlas + layout, so it can rerun without rebuilding the atlas.
"""
import json
import sys
from io import BytesIO
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
WS = ROOT.parent
SRC = ROOT / "fur-prototype"
OUT = ROOT / "fur-craft" / "a13-atlas"

for _p in (ROOT / "qa-gauntlet", WS / "anthroforge-app"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
from core.geometry import pack_glb  # noqa: E402
from validate_glb import parse_glb_bytes, read_accessor, read_buffer_view  # noqa: E402


def remap_atlas_glb(src_glb_bytes, layout_slots, atlas_png_bytes, slot_for_mat=None):
    """Remap a multi-material fur-card GLB onto a single-texture atlas GLB."""
    g, old_bin = parse_glb_bytes(src_glb_bytes)
    if slot_for_mat is None:
        slot_for_mat = {0: 0, 1: 1}

    uv_payloads = {}
    for mesh in g["meshes"]:
        for prim in mesh["primitives"]:
            u0, v0, u1, v1 = layout_slots[slot_for_mat[prim["material"]]]["uv_gltf"]
            ai = prim["attributes"]["TEXCOORD_0"]
            acc = g["accessors"][ai]
            bvi = acc["bufferView"]
            bv = g["bufferViews"][bvi]
            payload = bytearray(uv_payloads.get(bvi, read_buffer_view(g, old_bin, bvi)))
            aoff = acc.get("byteOffset", 0)
            stride = bv.get("byteStride")
            count = acc["count"]
            if stride and stride != 8:
                uv = read_accessor(g, old_bin, ai).astype("<f4").copy()
                uv[:, 0] = u0 + uv[:, 0] * (u1 - u0)
                uv[:, 1] = v0 + uv[:, 1] * (v1 - v0)
                for i in range(count):
                    pos = aoff + i * stride
                    payload[pos:pos + 8] = uv[i].tobytes()
            else:
                n = count * 8
                uv = np.frombuffer(bytes(payload[aoff:aoff + n]), dtype="<f4").reshape(-1, 2).copy()
                uv[:, 0] = u0 + uv[:, 0] * (u1 - u0)
                uv[:, 1] = v0 + uv[:, 1] * (v1 - v0)
                payload[aoff:aoff + n] = uv.astype("<f4").tobytes()
            uv_payloads[bvi] = bytes(payload)

    img_views = {im["bufferView"] for im in g.get("images", []) if "bufferView" in im}
    new_views = []
    new_bin = bytearray()
    view_map = {}

    for bvi, bv in enumerate(g["bufferViews"]):
        if bvi in img_views:
            view_map[bvi] = None
            continue
        payload = uv_payloads.get(bvi, read_buffer_view(g, old_bin, bvi))
        pad = (-len(new_bin)) % 4
        if pad:
            new_bin.extend(b"\x00" * pad)
        nv = {"buffer": 0, "byteOffset": len(new_bin), "byteLength": len(payload)}
        if "target" in bv:
            nv["target"] = bv["target"]
        if "byteStride" in bv:
            nv["byteStride"] = bv["byteStride"]
        new_bin.extend(payload)
        view_map[bvi] = len(new_views)
        new_views.append(nv)

    pad = (-len(new_bin)) % 4
    if pad:
        new_bin.extend(b"\x00" * pad)
    atlas_view = len(new_views)
    new_views.append({"buffer": 0, "byteOffset": len(new_bin), "byteLength": len(atlas_png_bytes)})
    new_bin.extend(atlas_png_bytes)

    for acc in g["accessors"]:
        acc["bufferView"] = view_map[acc["bufferView"]]
    g["bufferViews"] = new_views
    g["buffers"] = [{"byteLength": len(new_bin)}]
    g["images"] = [{"bufferView": atlas_view, "mimeType": "image/png", "name": "fur_atlas_2048"}]
    g["textures"] = [{"sampler": 0, "source": 0}]
    g["materials"] = [{
        "name": "FurCardAtlas", "doubleSided": True, "alphaMode": "BLEND",
        "pbrMetallicRoughness": {"baseColorTexture": {"index": 0},
                                 "metallicFactor": 0.0, "roughnessFactor": 0.85},
    }]
    for mesh in g["meshes"]:
        for prim in mesh["primitives"]:
            prim["material"] = 0

    return pack_glb(g, bytes(new_bin))


if __name__ == "__main__":
    from PIL import Image

    layout = json.loads((OUT / "fur_atlas_layout.json").read_text())["slots"]
    atlas_img = Image.open(OUT / "fur_atlas_2048.png")
    atlas_buf = BytesIO()
    atlas_img.save(atlas_buf, format="PNG")
    atlas_png = atlas_buf.getvalue()

    src = (SRC / "fur_cards_lod0.glb").read_bytes()
    outb = remap_atlas_glb(src, layout, atlas_png)
    (OUT / "fur_cards_lod0_atlas.glb").write_bytes(outb)
    print("remapped GLB:", len(outb), "bytes (orig", len(src), ")")

    # self-check: re-read and confirm UV ranges sit inside the right rects
    g2, bin2 = parse_glb_bytes(outb)
    for pi, prim in enumerate(g2["meshes"][0]["primitives"]):
        uv = read_accessor(g2, bin2, prim["attributes"]["TEXCOORD_0"])
        u0, v0, u1, v1 = layout[pi]["uv_gltf"]
        print(f"prim{pi}: u[{uv[:,0].min():.4f},{uv[:,0].max():.4f}] in [{u0:.4f},{u1:.4f}] | "
              f"v[{uv[:,1].min():.4f},{uv[:,1].max():.4f}] in [{v0:.4f},{v1:.4f}] | n={len(uv)}")
