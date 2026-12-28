"""Stage 1b: dump the imported scene to an interchange file for the DAE writer.

Blender 5.2 has no Collada exporter, so write_dae.py builds the DAE
from this dump. Everything geometry-side is baked to WORLD space at rest pose;
skin weights are dumped raw (all influences) — normalisation is the writer's
job so the SL profile rule (top-4, renormalise) is explicit there.

By default, non-zero shape-key deltas are folded into world-space base
positions and normals and per-key .npz arrays are omitted. Pass
--include-morphs to keep raw Basis geometry and dump every non-Basis shape key
for diagnostic Collada morph output.

Run: blender -b --factory-startup --python dump_interchange.py -- <src.glb> <out.npz> <out.json> <texdir> [--include-morphs]
"""
import argparse
import json
import os
import sys

import numpy as np

try:
    import bpy
except ImportError:
    bpy = None


def parse_args(argv=None):
    if argv is None:
        argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    parser = argparse.ArgumentParser(
        description="Dump an imported Blender scene to an interchange JSON/NPZ for write_dae.py."
    )
    parser.add_argument("src", help="Source GLB/glTF file path")
    parser.add_argument("npz", help="Output interchange .npz path")
    parser.add_argument("jsonpath", help="Output interchange .json path")
    parser.add_argument("texdir", help="Directory for extracted textures")
    parser.add_argument(
        "--include-morphs",
        action="store_true",
        default=False,
        help="Write raw Basis positions and per-key world-space arrays instead of baking active shape keys.",
    )
    return parser.parse_args(argv)


def recompute_vertex_normals(pos, polys, fallback_nrm):
    """Compute smooth area-weighted per-vertex normals from positions and polygons."""
    pos = np.asarray(pos, dtype=np.float64)
    fallback_nrm = np.asarray(fallback_nrm, dtype=np.float64)
    n_verts = len(pos)
    if n_verts == 0 or not polys:
        return fallback_nrm.copy()

    tris = []
    for p in polys:
        for k in range(1, len(p) - 1):
            tris.append((p[0], p[k], p[k + 1]))
    if not tris:
        return fallback_nrm.copy()

    tri_idx = np.asarray(tris, dtype=np.int64)
    v0 = pos[tri_idx[:, 0]]
    v1 = pos[tri_idx[:, 1]]
    v2 = pos[tri_idx[:, 2]]
    face_nrm = np.cross(v1 - v0, v2 - v0)

    acc = np.zeros((n_verts, 3), dtype=np.float64)
    np.add.at(acc, tri_idx[:, 0], face_nrm)
    np.add.at(acc, tri_idx[:, 1], face_nrm)
    np.add.at(acc, tri_idx[:, 2], face_nrm)

    norms = np.linalg.norm(acc, axis=1, keepdims=True)
    valid = norms[:, 0] > 1e-12
    out = fallback_nrm.copy()
    out[valid] = acc[valid] / norms[valid]
    return out


def fold_shape_keys(pos_local, normals_local, polys, shape_keys_local, rot, translation, include_morphs=False):
    """Prepare world-space base positions/normals and optional per-key arrays.

    Args:
        pos_local: (N, 3) float64 local-space base vertex positions.
        normals_local: (N, 3) float64 local-space base vertex normals.
        polys: list of polygon vertex-index lists.
        shape_keys_local: iterable of dicts with keys:
            - 'name': str
            - 'value': float
            - 'co': (N, 3) float64 local-space target positions
            - 'relative_co': optional (N, 3) float64 reference positions (defaults to pos_local)
            - 'mute': optional bool (default False)
        rot: (3, 3) float64 world rotation/scale matrix (mw[:3, :3]).
        translation: (3,) float64 world translation vector (mw[:3, 3]).
        include_morphs: if True, keep raw Basis and return per-key world arrays.

    Returns:
        (pos_w, nrm_w, key_arrays, keys_meta, baked_keys_meta, dropped_key_count)
    """
    pos_local = np.asarray(pos_local, dtype=np.float64)
    normals_local = np.asarray(normals_local, dtype=np.float64)
    rot = np.asarray(rot, dtype=np.float64)
    translation = np.asarray(translation, dtype=np.float64)

    nrm_w_base = normals_local @ rot.T
    nrm_w_base /= (np.linalg.norm(nrm_w_base, axis=1, keepdims=True) + 1e-12)

    key_arrays = {}
    keys_meta = []
    baked_keys_meta = []

    if include_morphs:
        pos_w = pos_local @ rot.T + translation
        for sk in shape_keys_local:
            kp = np.asarray(sk["co"], dtype=np.float64)
            key_arrays[sk["name"]] = kp @ rot.T + translation
            keys_meta.append({"name": sk["name"], "value": float(sk["value"])})
        return pos_w, nrm_w_base, key_arrays, keys_meta, baked_keys_meta, 0

    pos_baked_local = pos_local.copy()
    for sk in shape_keys_local:
        if sk.get("mute", False):
            continue
        val = float(sk["value"])
        if val == 0.0:
            continue
        ref_co = pos_local if sk.get("relative_co") is None else np.asarray(sk["relative_co"], dtype=np.float64)
        kp = np.asarray(sk["co"], dtype=np.float64)
        pos_baked_local += val * (kp - ref_co)
        baked_keys_meta.append({"name": sk["name"], "value": val})

    pos_w = pos_baked_local @ rot.T + translation
    if baked_keys_meta:
        baked_normals_local = recompute_vertex_normals(pos_baked_local, polys, normals_local)
        nrm_w = baked_normals_local @ rot.T
        nrm_w /= (np.linalg.norm(nrm_w, axis=1, keepdims=True) + 1e-12)
    else:
        nrm_w = nrm_w_base

    dropped_key_count = len(shape_keys_local)
    return pos_w, nrm_w, key_arrays, keys_meta, baked_keys_meta, dropped_key_count


def main(argv=None):
    if bpy is None:
        raise RuntimeError("dump_interchange.py must be run inside Blender (bpy not available).")

    args = parse_args(argv)
    SRC, NPZ, JSONPATH, TEXDIR = args.src, args.npz, args.jsonpath, args.texdir
    include_morphs = args.include_morphs
    os.makedirs(TEXDIR, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=SRC)

    arm = next((o for o in bpy.data.objects if o.type == "ARMATURE"), None)
    if arm is not None:
        arm.data.pose_position = "REST"
    bpy.context.view_layer.update()

    arrays = {}
    meta = {"meshes": [], "bones": [], "materials": [], "fps": bpy.context.scene.render.fps}

    # ---------- materials ----------
    mat_index = {}
    for i, mat in enumerate(bpy.data.materials):
        mat_index[mat.name] = i
        color = [1.0, 1.0, 1.0, 1.0]
        tex_name = None
        if mat.node_tree:
            for node in mat.node_tree.nodes:
                if node.type == "BSDF_PRINCIPLED":
                    bc = node.inputs["Base Color"].default_value
                    color = [float(bc[0]), float(bc[1]), float(bc[2]), float(bc[3])]
                    break
            # glTF importer routes textures through a node group, so the Base
            # Color input may have no direct TEX_IMAGE link: take the material's
            # first image texture node as the diffuse map.
            for node in mat.node_tree.nodes:
                if node.type == "TEX_IMAGE" and node.image:
                    img = node.image
                    tex_name = os.path.splitext(img.name)[0] + ".png"
                    out = os.path.join(TEXDIR, tex_name)
                    try:
                        img.save_render(out)
                    except Exception as e:
                        print("TEX SAVE FAIL", img.name, e)
                        tex_name = None
                    break
        else:
            color = [float(c) for c in mat.diffuse_color]
        meta["materials"].append({"name": mat.name, "color": color, "texture": tex_name})

    # ---------- skeleton ----------
    bone_names = []
    if arm:
        arm_world = np.array(arm.matrix_world)
        for b in arm.data.bones:
            bone_names.append(b.name)
            rest_world = arm.matrix_world @ b.matrix_local
            meta["bones"].append({
                "name": b.name,
                "parent": b.parent.name if b.parent else None,
                "rest_world": [float(x) for x in np.array(rest_world).ravel()],
            })
        meta["armature_world"] = [float(x) for x in arm_world.ravel()]
        meta["armature_name"] = arm.name

    # ---------- meshes ----------
    for obj in bpy.data.objects:
        if obj.type != "MESH":
            continue
        me = obj.data
        mw = np.array(obj.matrix_world)
        rot = mw[:3, :3]
        pos = np.array([v.co for v in me.vertices], dtype=np.float64)
        me.calc_loop_triangles()  # not used for polys; we keep polys + fan-triangulate in writer
        polys = []
        poly_mat = []
        for p in me.polygons:
            polys.append([int(i) for i in p.vertices])
            poly_mat.append(int(p.material_index))
        # normals per-vertex (split normals averaged — acceptable for prototype)
        normals = np.array([v.normal for v in me.vertices], dtype=np.float64)

        shape_keys_local = []
        if me.shape_keys:
            basis_block = me.shape_keys.key_blocks.get("Basis") or me.shape_keys.reference_key
            basis_co = (
                np.array([basis_block.data[i].co for i in range(len(me.vertices))], dtype=np.float64)
                if basis_block is not None
                else pos
            )
            block_cos = {}
            for kb in me.shape_keys.key_blocks:
                if kb.name == "Basis":
                    block_cos[kb.name] = basis_co
                    continue
                kp = np.array([kb.data[i].co for i in range(len(me.vertices))], dtype=np.float64)
                block_cos[kb.name] = kp
            for kb in me.shape_keys.key_blocks:
                if kb.name == "Basis":
                    continue
                rel_key = getattr(kb, "relative_key", None)
                rel_co = block_cos.get(rel_key.name, basis_co) if rel_key is not None else basis_co
                shape_keys_local.append({
                    "name": kb.name,
                    "value": float(kb.value),
                    "co": block_cos[kb.name],
                    "relative_co": rel_co,
                    "mute": bool(getattr(kb, "mute", False)),
                })

        pos_w, nrm_w, key_arrays, keys_meta, baked_keys_meta, dropped_key_count = fold_shape_keys(
            pos_local=pos,
            normals_local=normals,
            polys=polys,
            shape_keys_local=shape_keys_local,
            rot=rot,
            translation=mw[:3, 3],
            include_morphs=include_morphs,
        )

        # UVs: first layer, per-vertex from first loop using the vertex
        uv = np.zeros((len(me.vertices), 2))
        if me.uv_layers:
            layer = me.uv_layers[0].data
            seen = np.zeros(len(me.vertices), dtype=bool)
            for loop in me.loops:
                vi = loop.vertex_index
                if not seen[vi]:
                    uv[vi] = layer[loop.index].uv
                    seen[vi] = True
        key = f"mesh{len(meta['meshes'])}"
        arrays[key + "_pos"] = pos_w
        arrays[key + "_nrm"] = nrm_w
        arrays[key + "_uv"] = uv
        for kname, kp_w in key_arrays.items():
            arrays[f"{key}_key_{kname}"] = kp_w

        # weights: raw (group name -> weight) per vertex
        weights = []
        for v in me.vertices:
            weights.append([[obj.vertex_groups[g.group].name, float(g.weight)]
                            for g in v.groups if g.weight > 0.0])

        mats = [obj.material_slots[s].material.name if obj.material_slots[s].material else None
                for s in range(len(obj.material_slots))]
        parent_arm = obj.parent.name if obj.parent else None
        mesh_entry = {
            "key": key, "name": obj.name, "polys": polys, "poly_mat": poly_mat,
            "weights": weights, "shape_keys": keys_meta, "materials": mats,
            "skinned": parent_arm == (arm.name if arm else None) and len(obj.vertex_groups) > 0,
            "matrix_world": [float(x) for x in mw.ravel()],
        }
        if not include_morphs and (baked_keys_meta or dropped_key_count):
            mesh_entry["baked_shape_keys"] = baked_keys_meta
            mesh_entry["dropped_shape_keys"] = dropped_key_count
        meta["meshes"].append(mesh_entry)

    # ---------- animation (sampled local bone matrices) ----------
    anim_meta = None
    if arm and arm.animation_data and arm.animation_data.action:
        act = arm.animation_data.action
        f0, f1 = float(act.frame_range[0]), float(act.frame_range[1])
        arm.data.pose_position = "POSE"
        step = 2
        frames = list(range(int(np.floor(f0)), int(np.ceil(f1)) + 1, step))
        samples = {b.name: [] for b in arm.pose.bones}
        for f in frames:
            bpy.context.scene.frame_set(f)
            bpy.context.view_layer.update()
            for pb in arm.pose.bones:
                if pb.parent:
                    local = pb.parent.matrix.inverted() @ pb.matrix
                else:
                    local = pb.matrix.copy()
                samples[pb.name].append([float(x) for x in np.array(local).ravel()])
        anim_meta = {"name": act.name, "frames": frames,
                     "fps": meta["fps"], "samples": samples}
        arm.data.pose_position = "REST"
        bpy.context.view_layer.update()

    np.savez_compressed(NPZ, **arrays)
    meta["animation"] = ({"name": anim_meta["name"], "frames": anim_meta["frames"],
                          "fps": anim_meta["fps"]} if anim_meta else None)
    with open(JSONPATH, "w") as f:
        json.dump(meta, f)
    if anim_meta:
        np.savez_compressed(os.path.join(os.path.dirname(NPZ), "anim_samples.npz"),
                            **{k: np.array(v) for k, v in anim_meta["samples"].items()},
                            frames=np.array(anim_meta["frames"]))
    print("INTERCHANGE DUMPED", NPZ, JSONPATH)


if __name__ == "__main__":
    main()
