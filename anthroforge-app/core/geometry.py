"""Geometry layer — .target instances applied to a base mesh and GLB serialization.

The canonical slider record (core/sliders.py) is base-independent
semantics; the *instance* is the per-base vertex field. Instances on
disk are MakeHuman/MPFB ``.target`` files: sparse lines
``<vertex_index> <dx> <dy> <dz>`` under a ``# basemesh hm08`` header.

Units/axes (verified against the proof lineage's own QA numbers —
first-proof GRAVITY_V5.md v5.1 addendum: navel displacement at +1 is
forward 11.14 cm / down 6.99 cm, which only this mapping reproduces):

- .target deltas are in **decimetres**, in base.obj axis order.
- Base packages store positions as ``[obj.x, obj.z, obj.y] * 0.1 m``
  (frame 1, see core/bases.py), so a file delta ``(dx, dy, dz)`` maps
  to stored ``(dx, dz, dy) * 0.1`` metres.

Two instance shapes are supported, declared in the record's
``instances[<base_id>]`` entry:

- ``{"file": ...}`` — one linear field: ``pos = base + w * field``.
- ``{"components": {"combined": ..., "sag": ..., "gamma": g}}`` — a
  gravity-coupled field (the belly lineage): the combined file is
  ``LIN + SAG`` at +1, so ``LIN = combined - sag`` and
  ``pos = base + w * LIN + sign(w) * |w|**gamma * SAG``.
  This reproduces the authored shape function exactly, instead of
  linearly scaling a baked combined field.

A components entry may also carry ``"variants": {"contact": file}``:
an alternate combined field (the belly v5.2 thigh-contact build)
selectable per build; the sag decomposition is retained against the
variant, as the v5.2 record documents it.

An instance may instead (or additionally) declare ``"arrays"``: a
canonical-precision .npz pack under ``library/instances/`` with named
float64 fields (``linear``, optional ``sag``/``gamma``, optional
per-variant ``linear`` keys). When present, the arrays form wins —
the .target files remain the MPFB interchange form, but their 0.1 mm
rounding is coarser than the fold gate's thinnest margin in the
lineage (belly at +1: canonical min normal dot +0.0018).
"""

from __future__ import annotations

import json as _json
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import numpy as np

from .errors import GeometryError

DM_M = 0.1  # .target deltas are decimetres


def parse_target(path: str | Path, n_verts: int) -> np.ndarray:
    """Parse a MakeHuman .target file into a dense (n_verts, 3) field
    in stored base axes, metres. Raises GeometryError naming the file
    on any malformed line or out-of-range vertex index."""
    path = Path(path)
    if not isinstance(n_verts, int) or isinstance(n_verts, bool) or n_verts <= 0:
        raise GeometryError(f"target instance {path}: n_verts must be a positive integer")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise GeometryError(f"target instance {path}: cannot read ({exc})") from exc
    field = np.zeros((n_verts, 3), dtype=np.float64)
    seen: set[int] = set()
    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 4:
            raise GeometryError(
                f"target instance {path}:{lineno}: expected '<index> <dx> <dy> <dz>', "
                f"got {line!r}"
            )
        try:
            idx = int(parts[0])
            dx, dy, dz = (float(parts[1]), float(parts[2]), float(parts[3]))
        except ValueError as exc:
            raise GeometryError(
                f"target instance {path}:{lineno}: non-numeric entry {line!r}"
            ) from exc
        if not np.isfinite((dx, dy, dz)).all():
            raise GeometryError(
                f"target instance {path}:{lineno}: vertex deltas must be finite numbers"
            )
        if not (0 <= idx < n_verts):
            raise GeometryError(
                f"target instance {path}:{lineno}: vertex index {idx} outside "
                f"[0, {n_verts}) — instance does not belong to this base"
            )
        if idx in seen:
            raise GeometryError(
                f"target instance {path}:{lineno}: duplicate vertex index {idx}"
            )
        seen.add(idx)
        # file (dx, dy, dz) dm -> stored (dx, dz, dy) metres
        field[idx] = (dx * DM_M, dz * DM_M, dy * DM_M)
    if not seen:
        raise GeometryError(f"target instance {path}: no vertex deltas found")
    return field


@dataclass
class InstanceField:
    """A slider's field on one base, ready to evaluate at any value."""

    slider_id: str
    base_id: str
    linear: np.ndarray                       # (n_verts, 3) metres
    sag: Optional[np.ndarray] = None         # gravity component, if coupled
    gamma: float = 2.0

    def __post_init__(self) -> None:
        self.linear = np.asarray(self.linear, dtype=np.float64)
        if self.linear.ndim != 2 or self.linear.shape[1:] != (3,):
            raise GeometryError(
                f"slider {self.slider_id!r}: linear field must have shape (N, 3), "
                f"got {self.linear.shape}"
            )
        if not np.isfinite(self.linear).all():
            raise GeometryError(f"slider {self.slider_id!r}: linear field contains non-finite values")
        if self.sag is not None:
            self.sag = np.asarray(self.sag, dtype=np.float64)
            if self.sag.shape != self.linear.shape:
                raise GeometryError(
                    f"slider {self.slider_id!r}: sag field shape {self.sag.shape} "
                    f"does not match linear field {self.linear.shape}"
                )
            if not np.isfinite(self.sag).all():
                raise GeometryError(f"slider {self.slider_id!r}: sag field contains non-finite values")
        try:
            self.gamma = float(self.gamma)
        except (TypeError, ValueError) as exc:
            raise GeometryError(f"slider {self.slider_id!r}: gamma must be a finite positive number") from exc
        if not np.isfinite(self.gamma) or self.gamma <= 0:
            raise GeometryError(f"slider {self.slider_id!r}: gamma must be a finite positive number")

    def at(self, value: float) -> np.ndarray:
        """The displacement field at slider value ``value``."""
        try:
            w = float(value)
        except (TypeError, ValueError) as exc:
            raise GeometryError(f"slider {self.slider_id!r}: slider value must be finite") from exc
        if not np.isfinite(w):
            raise GeometryError(f"slider {self.slider_id!r}: slider value must be finite")
        disp = w * self.linear
        if self.sag is not None and w != 0.0:
            disp = disp + np.sign(w) * (abs(w) ** self.gamma) * self.sag
        return disp


def _resolve(workspace_root: Path, rel: str, slider_id: str) -> Path:
    # Confine the resolved path to the workspace: instance records
    # are library data, and a crafted "file"/"pack" entry must not be
    # able to walk out of the library (e.g. "../../etc/passwd").
    root = Path(workspace_root).resolve()
    p = (root / rel).resolve()
    if not p.is_relative_to(root):
        raise GeometryError(
            f"slider {slider_id!r}: instance path escapes the workspace: {rel} "
            f"(resolved to {p})"
        )
    if not p.is_file():
        raise GeometryError(
            f"slider {slider_id!r}: instance file not found: {rel} "
            f"(resolved to {p})"
        )
    return p


def load_instance(
    slider_id: str,
    instance: dict,
    base_id: str,
    n_verts: int,
    workspace_root: str | Path,
    *,
    variant: Optional[str] = None,
) -> InstanceField:
    """Load one record instance entry as an :class:`InstanceField`.

    ``instance`` is the record's ``instances[base_id]`` dict. File
    paths inside it are workspace-relative (the library convention:
    instances live with their proof, e.g.
    ``anthroforge-v2/bara-proof/body.muscle.target``)."""
    root = Path(workspace_root)
    if not isinstance(instance, dict):
        raise GeometryError(f"slider {slider_id!r}: instance for base {base_id!r} "
                            "must be an object with 'file' or 'components'")
    arrays = instance.get("arrays")
    if arrays is not None:
        # Canonical-precision form (library/instances/*.npz): the
        # .target interchange files round deltas to 0.1 mm, which moves
        # the belly lineage's thinnest fold-gate face across zero — the
        # app builds from the proofs' full-precision fields instead.
        pack_path = _resolve(root, arrays["pack"], slider_id)
        try:
            # Read inside the context manager: the extracted arrays
            # are .astype(np.float64) copies, so they outlive the file.
            # (np.load without `with` leaked the NpzFile handle.)
            with np.load(pack_path) as data:
                linear_key = arrays["linear"]
                if variant is not None:
                    variants = arrays.get("variants", {})
                    if variant not in variants:
                        raise GeometryError(
                            f"slider {slider_id!r}: unknown instance variant "
                            f"{variant!r} (declared: {sorted(variants) or 'none'})"
                        )
                    linear_key = variants[variant]["linear"]
                linear = data[linear_key].astype(np.float64)
                sag = (data[arrays["sag"]].astype(np.float64)
                       if arrays.get("sag") else None)
        except GeometryError:
            raise
        except (OSError, KeyError, ValueError) as exc:
            raise GeometryError(
                f"slider {slider_id!r}: unreadable instance pack {pack_path} ({exc})"
            ) from exc
        if linear.shape != (n_verts, 3):
            raise GeometryError(
                f"slider {slider_id!r}: instance pack field shape {linear.shape} "
                f"does not match base vertex count {n_verts}"
            )
        return InstanceField(
            slider_id=slider_id, base_id=base_id, linear=linear, sag=sag,
            gamma=float(arrays.get("gamma", 2.0)),
        )
    comps = instance.get("components")
    if comps is not None:
        combined_rel = comps.get("combined")
        if variant is not None:
            variants = comps.get("variants", {})
            if variant not in variants:
                raise GeometryError(
                    f"slider {slider_id!r}: unknown instance variant {variant!r} "
                    f"(declared: {sorted(variants) or 'none'})"
                )
            combined_rel = variants[variant]
        if not combined_rel or "sag" not in comps:
            raise GeometryError(
                f"slider {slider_id!r}: components instance needs 'combined' and 'sag'"
            )
        combined = parse_target(_resolve(root, combined_rel, slider_id), n_verts)
        sag = parse_target(_resolve(root, comps["sag"], slider_id), n_verts)
        return InstanceField(
            slider_id=slider_id, base_id=base_id,
            linear=combined - sag, sag=sag,
            gamma=float(comps.get("gamma", 2.0)),
        )
    rel = instance.get("file")
    if not rel:
        raise GeometryError(
            f"slider {slider_id!r}: instance for base {base_id!r} declares "
            "neither 'file' nor 'components'"
        )
    return InstanceField(
        slider_id=slider_id, base_id=base_id,
        linear=parse_target(_resolve(root, rel, slider_id), n_verts),
    )


def face_normals(positions: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """Unit face normals; degenerate faces get a zero normal."""
    tris = positions[triangles]
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    return np.divide(n, ln, out=np.zeros_like(n), where=ln > 0)


def vertex_normals(positions: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """Smooth per-vertex unit normals averaged over incident faces."""
    fn = np.ascontiguousarray(face_normals(positions, triangles), dtype=np.float32)
    if not np.isfinite(fn).all():
        raise GeometryError("write_glb: computed normals contain non-finite values")
    vn = np.zeros_like(positions, dtype=np.float32)
    flat = triangles.ravel()
    np.add.at(vn, flat, np.repeat(fn, 3, axis=0))
    ln = np.linalg.norm(vn, axis=1, keepdims=True)
    return np.divide(vn, ln, out=np.zeros_like(vn), where=ln > 0).astype(np.float32)


def count_flips(
    base_positions: np.ndarray,
    positions: np.ndarray,
    triangles: np.ndarray,
    face_mask: Optional[np.ndarray] = None,
) -> int:
    """Fold gate: faces whose normal flipped vs the base pose — the
    hard QA gate every proof in the lineage ships against (0 flips at
    +1). ``face_mask`` restricts the count (e.g. body faces only)."""
    nb = face_normals(base_positions, triangles)
    nn = face_normals(positions, triangles)
    dots = np.einsum("ij,ij->i", nb, nn)
    if face_mask is not None:
        dots = dots[face_mask]
    return int((dots < 0).sum())


def degenerate_face_mask(positions: np.ndarray, triangles: np.ndarray, *, area_epsilon: float = 1e-12) -> np.ndarray:
    """Return a per-face mask for collapsed or non-finite triangles."""
    if positions.ndim != 2 or positions.shape[1] != 3:
        raise GeometryError(f"positions must have shape (N, 3), got {positions.shape}")
    if triangles.ndim != 2 or triangles.shape[1] != 3:
        raise GeometryError(f"triangles must have shape (M, 3), got {triangles.shape}")
    if triangles.size and (triangles.min() < 0 or triangles.max() >= len(positions)):
        raise GeometryError("triangle index is outside the vertex array")
    tri = positions[triangles]
    cross = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    magnitude = np.linalg.norm(cross, axis=1)
    return ~np.isfinite(magnitude) | (magnitude <= area_epsilon)


def count_degenerate_faces(positions: np.ndarray, triangles: np.ndarray, *, area_epsilon: float = 1e-12) -> int:
    """Count faces with cross-product magnitude at or below epsilon (m^2)."""
    return int(degenerate_face_mask(positions, triangles, area_epsilon=area_epsilon).sum())


def _validate_mesh_arrays(positions: np.ndarray, triangles: np.ndarray, label: str = "write_glb") -> tuple[np.ndarray, np.ndarray]:
    source_positions = np.asarray(positions)
    source_triangles = np.asarray(triangles)
    if source_positions.ndim != 2 or source_positions.shape[1:] != (3,) or not len(source_positions):
        raise GeometryError(
            f"{label}: positions must have non-empty shape (N, 3), got {source_positions.shape}"
        )
    if source_triangles.ndim != 2 or source_triangles.shape[1:] != (3,) or not len(source_triangles):
        raise GeometryError(
            f"{label}: triangles must have non-empty shape (M, 3), got {source_triangles.shape}"
        )
    if not np.issubdtype(source_triangles.dtype, np.integer):
        raise GeometryError(f"{label}: triangle indices must be integers")
    if source_triangles.min() < 0 or source_triangles.max() >= len(source_positions):
        raise GeometryError(f"{label}: triangle index is outside the vertex array")
    pos = np.ascontiguousarray(source_positions, dtype=np.float32)
    tris = np.ascontiguousarray(source_triangles, dtype=np.uint32)
    if not np.isfinite(pos).all():
        raise GeometryError(
            f"{label}: vertex positions contain non-finite values (NaN or infinity) — "
            "refusing to write an invalid GLB"
        )
    return pos, tris


def write_glb(
    path: str | Path,
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    skin: Optional[dict[str, Any]] = None,
    morph_targets: Optional[list[dict[str, Any]]] = None,
    morph_weights: Optional[list[float]] = None,
    extra_primitives: Optional[list[dict[str, Any]]] = None,
    colors: Optional[np.ndarray] = None,
    mesh_name: str = "body",
) -> Path:
    """Write a valid GLB 2.0 binary file.

    When ``skin`` is omitted, writes a minimal geometry-only GLB
    (backward-compatible with proof-lineage geometry callers).
    When ``skin`` is provided, serializes the single-armature 36-bone
    glTF ``skins`` hierarchy (CONTRACT_BONES + inverseBindMatrices),
    ``JOINTS_0``, ``WEIGHTS_0``, optional ``morph_targets`` (POSITION
    deltas + targetNames + weights), and ``extra_primitives`` (attached
    modular anatomy/hair meshes bound to the same armature).
    """
    pos, tris = _validate_mesh_arrays(positions, triangles, "write_glb")
    vn = vertex_normals(pos, tris)

    bin_parts: list[bytes] = []
    views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    offset = 0

    def add_buffer_accessor(
        arr: np.ndarray,
        component_type: int,
        acc_type: str,
        *,
        target: Optional[int] = None,
        with_minmax: bool = False,
    ) -> int:
        nonlocal offset
        contig = np.ascontiguousarray(arr)
        raw_bytes = contig.tobytes()
        padded = raw_bytes + b"\x00" * (-len(raw_bytes) % 4)
        bv_entry: dict[str, Any] = {
            "buffer": 0,
            "byteOffset": offset,
            "byteLength": len(raw_bytes),
        }
        if target is not None:
            bv_entry["target"] = target
        bv_idx = len(views)
        views.append(bv_entry)
        bin_parts.append(padded)
        offset += len(padded)

        acc_entry: dict[str, Any] = {
            "bufferView": bv_idx,
            "componentType": component_type,
            "count": int(len(contig)) if acc_type != "SCALAR" else int(contig.size),
            "type": acc_type,
        }
        if with_minmax:
            acc_entry["min"] = contig.min(axis=0).tolist()
            acc_entry["max"] = contig.max(axis=0).tolist()
        acc_idx = len(accessors)
        accessors.append(acc_entry)
        return acc_idx

    def build_primitive_json(
        p_pos: np.ndarray,
        p_vn: np.ndarray,
        p_tris: np.ndarray,
        *,
        p_colors: Optional[np.ndarray] = None,
        p_joints: Optional[np.ndarray] = None,
        p_weights: Optional[np.ndarray] = None,
        p_targets: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        pos_acc = add_buffer_accessor(p_pos, 5126, "VEC3", target=34962, with_minmax=True)
        nrm_acc = add_buffer_accessor(p_vn, 5126, "VEC3", target=34962)
        idx_acc = add_buffer_accessor(p_tris.ravel(), 5125, "SCALAR", target=34963)
        attrs: dict[str, int] = {"POSITION": pos_acc, "NORMAL": nrm_acc}
        if p_colors is not None:
            col = np.ascontiguousarray(p_colors, dtype=np.float32)
            if col.shape != (len(p_pos), 4):
                raise GeometryError(f"write_glb: COLOR_0 shape {col.shape} != ({len(p_pos)}, 4)")
            attrs["COLOR_0"] = add_buffer_accessor(col, 5126, "VEC4", target=34962)
        if p_joints is not None and p_weights is not None:
            j_arr = np.ascontiguousarray(p_joints, dtype=np.uint16)
            w_arr = np.ascontiguousarray(p_weights, dtype=np.float32)
            if j_arr.shape != (len(p_pos), 4) or w_arr.shape != (len(p_pos), 4):
                raise GeometryError(
                    f"write_glb: JOINTS_0/WEIGHTS_0 must have shape ({len(p_pos)}, 4)"
                )
            if not np.isfinite(w_arr).all():
                raise GeometryError("write_glb: WEIGHTS_0 contains non-finite values")
            attrs["JOINTS_0"] = add_buffer_accessor(j_arr, 5123, "VEC4", target=34962)
            attrs["WEIGHTS_0"] = add_buffer_accessor(w_arr, 5126, "VEC4", target=34962)

        prim_json: dict[str, Any] = {
            "attributes": attrs,
            "indices": idx_acc,
            "mode": 4,
        }
        if p_targets:
            target_entries: list[dict[str, int]] = []
            for t in p_targets:
                tdelta = np.ascontiguousarray(t["positions"], dtype=np.float32)
                if tdelta.shape != p_pos.shape:
                    raise GeometryError(
                        f"write_glb: morph target {t.get('name')!r} shape {tdelta.shape} "
                        f"does not match mesh vertex shape {p_pos.shape}"
                    )
                if not np.isfinite(tdelta).all():
                    raise GeometryError(f"write_glb: morph target {t.get('name')!r} has non-finite deltas")
                t_acc = add_buffer_accessor(tdelta, 5126, "VEC3", target=34962, with_minmax=True)
                target_entries.append({"POSITION": t_acc})
            prim_json["targets"] = target_entries
        return prim_json

    body_joints = skin["joints_0"] if skin is not None else None
    body_weights = skin["weights_0"] if skin is not None else None
    body_prim = build_primitive_json(
        pos,
        vn,
        tris,
        p_colors=colors,
        p_joints=body_joints,
        p_weights=body_weights,
        p_targets=morph_targets,
    )

    body_mesh_entry: dict[str, Any] = {
        "name": mesh_name,
        "primitives": [body_prim],
    }
    if morph_targets:
        target_names = [str(t.get("name", f"target_{i}")) for i, t in enumerate(morph_targets)]
        weights_list = (
            [float(w) for w in morph_weights]
            if morph_weights is not None
            else [float(t.get("weight", 0.0)) for t in morph_targets]
        )
        body_mesh_entry["weights"] = weights_list
        body_mesh_entry["extras"] = {"targetNames": target_names}

    meshes: list[dict[str, Any]] = [body_mesh_entry]

    # Attached modular part meshes (each part primitive becomes a named skinned mesh object)
    extra_mesh_indices: list[tuple[str, int, bool]] = []
    for ep in extra_primitives or []:
        ep_pos, ep_tris = _validate_mesh_arrays(ep["positions"], ep["triangles"], f"write_glb({ep.get('name', 'part')})")
        ep_vn = vertex_normals(ep_pos, ep_tris)
        ep_skinned = skin is not None and ep.get("joints_0") is not None and ep.get("weights_0") is not None
        ep_prim = build_primitive_json(
            ep_pos,
            ep_vn,
            ep_tris,
            p_colors=ep.get("colors"),
            p_joints=ep.get("joints_0") if ep_skinned else None,
            p_weights=ep.get("weights_0") if ep_skinned else None,
            p_targets=ep.get("morph_targets"),
        )
        ep_name = str(ep.get("name", f"part_{len(meshes)}"))
        ep_mesh: dict[str, Any] = {"name": ep_name, "primitives": [ep_prim]}
        if ep.get("morph_targets"):
            ep_t_names = [str(t.get("name", f"target_{i}")) for i, t in enumerate(ep["morph_targets"])]
            ep_w = [float(t.get("weight", 0.0)) for t in ep["morph_targets"]]
            ep_mesh["weights"] = ep_w
            ep_mesh["extras"] = {"targetNames": ep_t_names}
        meshes.append(ep_mesh)
        extra_mesh_indices.append((ep_name, len(meshes) - 1, ep_skinned))

    nodes: list[dict[str, Any]] = []
    scene_roots: list[int] = []
    skins_json: list[dict[str, Any]] = []

    if skin is None:
        nodes.append({"mesh": 0, "name": mesh_name})
        scene_roots.append(0)
        for ep_name, m_idx, _ in extra_mesh_indices:
            nodes.append({"mesh": m_idx, "name": ep_name})
            scene_roots.append(len(nodes) - 1)
    else:
        bone_names: list[str] = list(skin["bone_names"])
        parents: dict[str, Optional[str]] = dict(skin["parents"])
        local_tr: dict[str, list[float]] = dict(skin["local_translations"])
        ibms = np.ascontiguousarray(skin["inverse_bind_matrices"], dtype=np.float32).reshape(len(bone_names), 16)
        ibm_acc = add_buffer_accessor(ibms, 5126, "MAT4")

        # Node 0 is the single Armature container node so Blender imports exactly 1 ARMATURE object
        armature_node_idx = 0
        nodes.append({"name": "AnthroForgeRig", "children": []})
        scene_roots.append(armature_node_idx)

        bone_node_idx: dict[str, int] = {}
        for bname in bone_names:
            ni = len(nodes)
            bone_node_idx[bname] = ni
            tr = [float(v) for v in local_tr.get(bname, [0.0, 0.0, 0.0])]
            nodes.append({"name": bname, "translation": tr})

        children_map: dict[int, list[int]] = {}
        root_joint_indices: list[int] = []
        for bname in bone_names:
            ni = bone_node_idx[bname]
            pname = parents.get(bname)
            if pname is None:
                root_joint_indices.append(ni)
            else:
                pni = bone_node_idx[pname]
                children_map.setdefault(pni, []).append(ni)

        for pni, ch in children_map.items():
            nodes[pni]["children"] = ch

        joint_indices = [bone_node_idx[bname] for bname in bone_names]
        skins_json.append({
            "name": "AnthroForgeRig",
            "skeleton": root_joint_indices[0],
            "joints": joint_indices,
            "inverseBindMatrices": ibm_acc,
        })

        # Parent skinned mesh nodes under the Armature container node (standard Blender glTF layout)
        armature_children = list(root_joint_indices)
        body_node_idx = len(nodes)
        nodes.append({"name": mesh_name, "mesh": 0, "skin": 0})
        armature_children.append(body_node_idx)

        for ep_name, m_idx, ep_skinned in extra_mesh_indices:
            ep_node: dict[str, Any] = {"name": ep_name, "mesh": m_idx}
            if ep_skinned:
                ep_node["skin"] = 0
            ep_ni = len(nodes)
            nodes.append(ep_node)
            armature_children.append(ep_ni)

        nodes[armature_node_idx]["children"] = armature_children

    bin_blob = b"".join(bin_parts)
    gltf: dict[str, Any] = {
        "asset": {"version": "2.0", "generator": "AnthroForge core.geometry"},
        "scene": 0,
        "scenes": [{"nodes": scene_roots}],
        "nodes": nodes,
        "meshes": meshes,
        "buffers": [{"byteLength": len(bin_blob)}],
        "bufferViews": views,
        "accessors": accessors,
    }
    if skins_json:
        gltf["skins"] = skins_json

    # glTF: the JSON chunk is padded with spaces (0x20), the BIN chunk
    # with zeros — strict parsers reject NUL-padded JSON.
    raw_json = _json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    json_blob = raw_json + b" " * (-len(raw_json) % 4)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        fh.write(struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(json_blob) + 8 + len(bin_blob)))
        fh.write(struct.pack("<I4s", len(json_blob), b"JSON"))
        fh.write(json_blob)
        fh.write(struct.pack("<I4s", len(bin_blob), b"BIN\x00"))
        fh.write(bin_blob)
    return path
