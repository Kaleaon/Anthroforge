#!/usr/bin/env python3
"""Repeatable CLI intake compiler for external packs in ``anthroforge-models``.

Capabilities:
- Automatic reassembly of ``.chunkNNN`` files verified against ``.CHUNKS.json``
  per-chunk and whole-file SHA-256 hashes (never modifies source packs).
- Pure stdlib + NumPy parsing of glTF 2.0 / GLB, Kaydara Binary FBX (v7100–v7700),
  OBJ, and binary/ASCII STL meshes.
- Unit normalization to glTF Y-up metres and compact proxy GLB generation
  (strictly compact runtime assets, never committing multi-GB source archives).
- Emission of ``core.anatomy``-validated ``part.json`` (``anthroforge.part`` v1),
  ``intake_manifest.json`` with SHA-256 provenance, and ``library/intake/INDEX.json``.
- ``--dry-run`` audit mode reporting triangle counts, format support, chunk
  integrity, and license metadata without writing to disk.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
import tempfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
APP_ROOT = SCRIPT_DIR.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from core.anatomy import validate_part_manifest
from core.geometry import write_glb

DEFAULT_INTAKE_ROOT = APP_ROOT / "library" / "intake"
DEFAULT_MODELS_ROOT = APP_ROOT.parent.parent / "anthroforge-models"

SUPPORTED_MESH_EXTS = frozenset({".gltf", ".glb", ".fbx", ".obj", ".stl"})
UNSUPPORTED_SOURCE_EXTS = frozenset({".blend", ".ma", ".mb", ".unitypackage", ".psd", ".vrm", ".clip"})

# Curated defaults for known high-value reference packs (any unknown pack falls back cleanly).
PACK_PRESETS: dict[str, dict[str, Any]] = {
    "puma_concolor_msbmamm214485": {
        "slug": "puma_concolor_msbmamm214485",
        "part_id": "intake.skull.puma_concolor_msbmamm214485",
        "sockets": ["head.skull_reference"],
        "skin_bones": ["Head"],
        "target_extent_m": 0.22,
        "preferred_mesh": "scene.gltf",
        "role": "cranial_reference",
    },
    "orc_skull": {
        "slug": "orc_skull",
        "part_id": "intake.skull.orc_skull",
        "sockets": ["head.skull_reference"],
        "skin_bones": ["Head"],
        "target_extent_m": 0.28,
        "preferred_mesh": "scene.gltf",
        "role": "cranial_reference",
    },
    "Dragon Model Base (Zairiza)": {
        "slug": "dragon_model_base_zairiza",
        "part_id": "intake.base.dragon_model_base_zairiza",
        "sockets": ["body.reference_base"],
        "skin_bones": ["Root", "Pelvis", "Spine1", "Chest", "Neck", "Head"],
        "target_extent_m": 1.85,
        "preferred_mesh": "DragonModel_SFW_Import.fbx",
        "role": "species_body_reference",
    },
    "KFM-G-A001_Tiger_Parts": {
        "slug": "kfm_g_a001_tiger_parts",
        "part_id": "intake.parts.kfm_g_a001_tiger_head",
        "sockets": ["head.species_reference", "pelvis.tail"],
        "skin_bones": ["Head", "Tail_1", "Tail_2", "Tail_3"],
        "target_extent_m": 0.34,
        "preferred_mesh": "KFM-G_A001_TigerHead.fbx",
        "role": "species_parts_reference",
    },
}


class IntakeError(RuntimeError):
    """Raised when chunk verification, parsing, or manifest validation fails."""


@dataclass
class ChunkVerificationResult:
    manifest_rel: str
    original_name: str
    expected_size: int
    expected_sha256: str
    chunk_count: int
    verified: bool
    reassembled_path: Path | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest": self.manifest_rel,
            "original_name": self.original_name,
            "expected_size": self.expected_size,
            "expected_sha256": self.expected_sha256,
            "chunk_count": self.chunk_count,
            "verified": self.verified,
            "error": self.error,
        }


@dataclass
class MeshData:
    positions: np.ndarray  # (N, 3) float64
    triangles: np.ndarray  # (T, 3) int64
    source_format: str
    source_rel: str
    original_vertices: int
    original_triangles: int


@dataclass
class PackAudit:
    pack_name: str
    slug: str
    part_id: str
    pack_dir: str
    formats_found: dict[str, int]
    supported_mesh_files: list[str]
    unsupported_files: list[str]
    chunk_manifests: list[dict[str, Any]]
    license_metadata: dict[str, Any]
    primary_mesh: str | None = None
    original_vertices: int = 0
    original_triangles: int = 0
    compiled_vertices: int = 0
    compiled_triangles: int = 0
    unit_normalization: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "pack_name": self.pack_name,
            "slug": self.slug,
            "part_id": self.part_id,
            "formats_found": self.formats_found,
            "supported_mesh_files": self.supported_mesh_files,
            "unsupported_files_count": len(self.unsupported_files),
            "chunk_manifests": self.chunk_manifests,
            "license": self.license_metadata,
            "primary_mesh": self.primary_mesh,
            "original_vertices": self.original_vertices,
            "original_triangles": self.original_triangles,
            "compiled_vertices": self.compiled_vertices,
            "compiled_triangles": self.compiled_triangles,
            "unit_normalization": self.unit_normalization,
            "warnings": self.warnings,
        }


def sha256_file(path: Path, *, chunk_bytes: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            buf = fh.read(chunk_bytes)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def slugify_pack_name(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", name.strip()).strip("_").lower()
    return s or "intake_pack"


def reassemble_chunked_file(
    chunks_json_path: Path,
    *,
    pack_root: Path,
    out_dir: Path | None = None,
    verify_only: bool = False,
) -> ChunkVerificationResult:
    """Verify ``.CHUNKS.json`` chunk SHA-256 digests and optionally reassemble into ``out_dir``."""
    manifest_rel = chunks_json_path.relative_to(pack_root).as_posix()
    try:
        doc = json.loads(chunks_json_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise IntakeError(f"{manifest_rel}: unreadable CHUNKS.json ({exc})") from exc

    orig_name = str(doc.get("original_name") or "")
    expected_size = int(doc.get("original_size", -1))
    expected_sha = str(doc.get("sha256") or "").lower()
    chunks = doc.get("chunks")
    if not orig_name or expected_size < 0 or not expected_sha or not isinstance(chunks, list) or not chunks:
        raise IntakeError(f"{manifest_rel}: malformed CHUNKS.json schema")

    parent_dir = chunks_json_path.parent
    whole_hasher = hashlib.sha256()
    total_size = 0
    out_path: Path | None = None
    out_fh = None
    try:
        if not verify_only:
            if out_dir is None:
                raise IntakeError("out_dir is required when verify_only=False")
            rel_parent = parent_dir.relative_to(pack_root)
            dest_dir = out_dir / rel_parent
            dest_dir.mkdir(parents=True, exist_ok=True)
            out_path = dest_dir / orig_name
            out_fh = out_path.open("wb")

        for entry in chunks:
            cname = str(entry["name"])
            c_expected_size = int(entry["size"])
            c_expected_sha = str(entry["sha256"]).lower()
            c_path = parent_dir / cname
            if not c_path.is_file():
                raise IntakeError(f"{manifest_rel}: missing chunk file {cname!r}")
            c_hasher = hashlib.sha256()
            c_size = 0
            with c_path.open("rb") as cfh:
                while True:
                    buf = cfh.read(1024 * 1024)
                    if not buf:
                        break
                    c_size += len(buf)
                    c_hasher.update(buf)
                    whole_hasher.update(buf)
                    if out_fh is not None:
                        out_fh.write(buf)
            if c_size != c_expected_size:
                raise IntakeError(
                    f"{manifest_rel}: chunk {cname!r} size {c_size} != expected {c_expected_size}"
                )
            if c_hasher.hexdigest() != c_expected_sha:
                raise IntakeError(
                    f"{manifest_rel}: chunk {cname!r} SHA-256 mismatch "
                    f"(got {c_hasher.hexdigest()[:12]}, expected {c_expected_sha[:12]})"
                )
            total_size += c_size
    finally:
        if out_fh is not None:
            out_fh.close()

    if total_size != expected_size:
        raise IntakeError(
            f"{manifest_rel}: reassembled size {total_size} != expected {expected_size}"
        )
    whole_sha = whole_hasher.hexdigest()
    if whole_sha != expected_sha:
        raise IntakeError(
            f"{manifest_rel}: whole-file SHA-256 mismatch "
            f"(got {whole_sha[:12]}, expected {expected_sha[:12]})"
        )

    return ChunkVerificationResult(
        manifest_rel=manifest_rel,
        original_name=orig_name,
        expected_size=expected_size,
        expected_sha256=expected_sha,
        chunk_count=len(chunks),
        verified=True,
        reassembled_path=out_path,
    )


def extract_license_metadata(pack_dir: Path) -> dict[str, Any]:
    """Parse license/attribution files (license.txt, README.txt, Terms of Use.*)."""
    meta: dict[str, Any] = {
        "tier": "study",
        "license_type": "private-study-archive",
        "redistribution_allowed": False,
        "source_files": [],
    }

    for lic_file in sorted(pack_dir.rglob("license.txt")):
        text = lic_file.read_text(encoding="utf-8", errors="replace")
        meta["source_files"].append(lic_file.relative_to(pack_dir).as_posix())
        for field_key, label in (
            ("title", "title"),
            ("source_url", "source"),
            ("author", "author"),
            ("license_type", "license type"),
            ("requirements", "requirements"),
        ):
            m = re.search(rf"\*\s*{re.escape(label)}:\s*(.+)", text, re.IGNORECASE)
            if m:
                meta[field_key] = m.group(1).strip()
        if "CC-BY" in str(meta.get("license_type", "")).upper() or "CC0" in str(meta.get("license_type", "")).upper():
            meta["tier"] = "build"
            meta["redistribution_allowed"] = True

    for readme in sorted(pack_dir.rglob("README.txt")):
        text = readme.read_text(encoding="utf-8", errors="replace")
        meta["source_files"].append(readme.relative_to(pack_dir).as_posix())
        m_copy = re.search(r"Copyrights?[^\n]+", text, re.IGNORECASE)
        if m_copy:
            meta.setdefault("copyright", m_copy.group(0).strip())
        m_auth = re.search(r"(?:制作者|Author)\s*[:：]\s*([^\r\n]+)", text, re.IGNORECASE)
        if m_auth:
            meta.setdefault("author", m_auth.group(1).strip())
        if meta["license_type"] == "private-study-archive":
            meta["license_type"] = "custom-creator-tos"

    for terms in sorted(pack_dir.rglob("*Terms*")):
        if terms.is_file():
            meta["source_files"].append(terms.relative_to(pack_dir).as_posix())
            if meta["license_type"] == "private-study-archive":
                meta["license_type"] = "custom-creator-tos-image"

    return meta


# ---------------------------------------------------------------------------
# Pure Python + NumPy Mesh Loaders (glTF/GLB, Binary FBX, OBJ, STL)
# ---------------------------------------------------------------------------

_GLTF_COMP_DTYPE = {
    5120: np.int8,
    5121: np.uint8,
    5122: np.int16,
    5123: np.uint16,
    5125: np.uint32,
    5126: np.float32,
}
_GLTF_TYPE_COMPS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def _read_gltf_accessor(
    gltf: dict[str, Any],
    buffers: list[bytes],
    acc_idx: int,
) -> np.ndarray:
    acc = gltf["accessors"][acc_idx]
    bv = gltf["bufferViews"][acc["bufferView"]]
    buf = buffers[bv["buffer"]]
    comp_dt = np.dtype(_GLTF_COMP_DTYPE[acc["componentType"]]).newbyteorder("<")
    n_comp = _GLTF_TYPE_COMPS[acc["type"]]
    count = int(acc["count"])
    offset = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    stride = int(bv.get("byteStride") or (comp_dt.itemsize * n_comp))
    if stride == comp_dt.itemsize * n_comp:
        arr = np.frombuffer(buf, dtype=comp_dt, count=count * n_comp, offset=offset)
        return arr.reshape(count, n_comp) if n_comp > 1 else arr.copy()
    out = np.empty((count, n_comp), dtype=comp_dt)
    for i in range(count):
        base = offset + i * stride
        out[i] = np.frombuffer(buf, dtype=comp_dt, count=n_comp, offset=base)
    return out if n_comp > 1 else out[:, 0]


def _load_gltf_or_glb(path: Path, *, staging_dir: Path | None, pack_root: Path) -> MeshData:
    if path.suffix.lower() == ".glb":
        raw = path.read_bytes()
        magic, _ver, _length = struct.unpack_from("<III", raw, 0)
        if magic != 0x46546C67:
            raise IntakeError(f"{path.name}: invalid GLB magic")
        json_len, json_type = struct.unpack_from("<II", raw, 12)
        if json_type != 0x4E4F534A:
            raise IntakeError(f"{path.name}: missing JSON chunk")
        gltf = json.loads(raw[20 : 20 + json_len].decode("utf-8"))
        bin_off = 20 + json_len
        buffers: list[bytes] = []
        if bin_off + 8 <= len(raw):
            bin_len, _bin_type = struct.unpack_from("<II", raw, bin_off)
            buffers.append(raw[bin_off + 8 : bin_off + 8 + bin_len])
    else:
        gltf = json.loads(path.read_text(encoding="utf-8"))
        buffers = []
        for b in gltf.get("buffers", []):
            uri = b.get("uri", "")
            cand = path.parent / uri
            if not cand.is_file() and staging_dir is not None:
                rel_parent = path.parent.relative_to(pack_root)
                cand = staging_dir / rel_parent / uri
            if not cand.is_file():
                raise IntakeError(f"{path.name}: missing buffer {uri!r}")
            buffers.append(cand.read_bytes())

    all_pos: list[np.ndarray] = []
    all_tris: list[np.ndarray] = []
    v_offset = 0
    for mesh in gltf.get("meshes", []):
        for prim in mesh.get("primitives", []):
            if prim.get("mode", 4) != 4:
                continue
            attrs = prim.get("attributes", {})
            if "POSITION" not in attrs:
                continue
            pos = _read_gltf_accessor(gltf, buffers, attrs["POSITION"]).astype(np.float64)
            if "indices" in prim:
                idx = _read_gltf_accessor(gltf, buffers, prim["indices"]).astype(np.int64).reshape(-1)
            else:
                idx = np.arange(len(pos), dtype=np.int64)
            n_t = len(idx) // 3
            if n_t == 0:
                continue
            tris = idx[: n_t * 3].reshape(-1, 3) + v_offset
            all_pos.append(pos)
            all_tris.append(tris)
            v_offset += len(pos)

    if not all_pos:
        raise IntakeError(f"{path.name}: no triangle primitives found")
    pos_cat = np.concatenate(all_pos, axis=0)
    tris_cat = np.concatenate(all_tris, axis=0)
    return MeshData(
        positions=pos_cat,
        triangles=tris_cat,
        source_format=path.suffix.lower().lstrip("."),
        source_rel=path.relative_to(pack_root).as_posix(),
        original_vertices=int(len(pos_cat)),
        original_triangles=int(len(tris_cat)),
    )


def _read_fbx_property(data: bytes, pos: int) -> tuple[Any, int]:
    code = chr(data[pos])
    pos += 1
    if code == "Y":
        return struct.unpack_from("<h", data, pos)[0], pos + 2
    if code == "C":
        return bool(data[pos]), pos + 1
    if code == "I":
        return struct.unpack_from("<i", data, pos)[0], pos + 4
    if code == "F":
        return struct.unpack_from("<f", data, pos)[0], pos + 4
    if code == "D":
        return struct.unpack_from("<d", data, pos)[0], pos + 8
    if code == "L":
        return struct.unpack_from("<q", data, pos)[0], pos + 8
    if code in ("S", "R"):
        length = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        val = data[pos : pos + length]
        return (val.decode("utf-8", errors="replace") if code == "S" else val), pos + length
    if code in ("f", "d", "l", "i", "b"):
        arr_len, encoding, comp_len = struct.unpack_from("<III", data, pos)
        pos += 12
        raw = data[pos : pos + comp_len]
        pos += comp_len
        if encoding == 1:
            raw = zlib.decompress(raw)
        dt_map = {"f": "<f4", "d": "<f8", "l": "<i8", "i": "<i4", "b": "u1"}
        return np.frombuffer(raw, dtype=dt_map[code], count=arr_len), pos
    raise IntakeError(f"unsupported FBX property type {code!r} at offset {pos - 1}")


def _load_binary_fbx(path: Path, *, pack_root: Path) -> MeshData:
    """Lightweight pure-Python Kaydara Binary FBX (v7100–v7700) Geometry extractor."""
    data = path.read_bytes()
    if not data.startswith(b"Kaydara FBX Binary  \x00"):
        raise IntakeError(f"{path.name}: not a Kaydara Binary FBX file")
    version = struct.unpack_from("<I", data, 23)[0]
    use_64 = version >= 7500
    hdr_fmt = "<QQQB" if use_64 else "<IIIB"
    hdr_size = struct.calcsize(hdr_fmt)
    null_size = 25 if use_64 else 13

    all_pos: list[np.ndarray] = []
    all_tris: list[np.ndarray] = []
    v_offset = 0

    def _walk(start: int, end: int, in_geom: bool = False) -> tuple[np.ndarray | None, np.ndarray | None]:
        nonlocal v_offset
        pos = start
        geom_verts: np.ndarray | None = None
        geom_pvi: np.ndarray | None = None
        while pos + hdr_size <= end:
            end_offset, num_props, prop_list_len, name_len = struct.unpack_from(hdr_fmt, data, pos)
            if end_offset == 0 and num_props == 0 and name_len == 0:
                break
            pos += hdr_size
            name = data[pos : pos + name_len].decode("ascii", errors="replace")
            pos += name_len
            props_end = pos + prop_list_len

            if in_geom and name in ("Vertices", "PolygonVertexIndex") and num_props >= 1:
                val, _ = _read_fbx_property(data, pos)
                if name == "Vertices" and isinstance(val, np.ndarray):
                    geom_verts = val.astype(np.float64).reshape(-1, 3)
                elif name == "PolygonVertexIndex" and isinstance(val, np.ndarray):
                    geom_pvi = val.astype(np.int64)
            elif name == "Objects":
                if props_end < end_offset - null_size:
                    _walk(props_end, end_offset - null_size, in_geom=False)
            elif name == "Geometry":
                if props_end < end_offset - null_size:
                    gv, gp = _walk(props_end, end_offset - null_size, in_geom=True)
                    if gv is not None and gp is not None and len(gv) > 0:
                        tris_list: list[tuple[int, int, int]] = []
                        poly: list[int] = []
                        for idx in gp:
                            if idx < 0:
                                poly.append(int(-idx - 1))
                                if len(poly) >= 3:
                                    v0 = poly[0]
                                    for k in range(1, len(poly) - 1):
                                        tris_list.append((v0 + v_offset, poly[k] + v_offset, poly[k + 1] + v_offset))
                                poly = []
                            else:
                                poly.append(int(idx))
                        if tris_list:
                            all_pos.append(gv)
                            all_tris.append(np.asarray(tris_list, dtype=np.int64))
                            v_offset += len(gv)
            pos = end_offset
        return geom_verts, geom_pvi

    _walk(27, len(data))
    if not all_pos:
        raise IntakeError(f"{path.name}: no Geometry meshes found in binary FBX")
    pos_cat = np.concatenate(all_pos, axis=0)
    tris_cat = np.concatenate(all_tris, axis=0)
    return MeshData(
        positions=pos_cat,
        triangles=tris_cat,
        source_format="fbx",
        source_rel=path.relative_to(pack_root).as_posix(),
        original_vertices=int(len(pos_cat)),
        original_triangles=int(len(tris_cat)),
    )


def _load_obj(path: Path, *, pack_root: Path) -> MeshData:
    verts: list[tuple[float, float, float]] = []
    tris: list[tuple[int, int, int]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("v "):
            parts = line.split()
            if len(parts) >= 4:
                verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
        elif line.startswith("f "):
            parts = line.split()[1:]
            idx = [int(p.split("/")[0]) - 1 for p in parts]
            for k in range(1, len(idx) - 1):
                tris.append((idx[0], idx[k], idx[k + 1]))
    if not verts or not tris:
        raise IntakeError(f"{path.name}: empty OBJ mesh")
    p_arr = np.asarray(verts, dtype=np.float64)
    t_arr = np.asarray(tris, dtype=np.int64)
    return MeshData(p_arr, t_arr, "obj", path.relative_to(pack_root).as_posix(), len(p_arr), len(t_arr))


def load_mesh_file(path: Path, *, staging_dir: Path | None, pack_root: Path) -> MeshData:
    ext = path.suffix.lower()
    if ext in (".gltf", ".glb"):
        return _load_gltf_or_glb(path, staging_dir=staging_dir, pack_root=pack_root)
    if ext == ".fbx":
        return _load_binary_fbx(path, pack_root=pack_root)
    if ext == ".obj":
        return _load_obj(path, pack_root=pack_root)
    raise IntakeError(f"unsupported mesh format: {ext!r}")


# ---------------------------------------------------------------------------
# Normalization & Compact Proxy Decimation
# ---------------------------------------------------------------------------

def normalize_to_yup_meters(
    positions: np.ndarray,
    *,
    target_extent_m: float | None = None,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Normalize arbitrary mesh coordinates to glTF Y-up metres grounded at y=0."""
    pos = np.asarray(positions, dtype=np.float64)
    finite = np.isfinite(pos).all(axis=1)
    if not np.all(finite):
        pos = np.where(finite[:, None], pos, 0.0)

    lo = pos.min(axis=0)
    hi = pos.max(axis=0)
    span = hi - lo
    max_ext = float(span.max())

    # Heuristic unit inference (mm / cm / dm / m) when extent is outside plausible metres
    if max_ext > 40.0:
        detected_units = "millimetres"
        scale = 0.001
    elif max_ext > 4.0:
        detected_units = "centimetres" if max_ext > 12.0 else "decimetres"
        scale = 0.01 if max_ext > 12.0 else 0.1
    else:
        detected_units = "metres"
        scale = 1.0

    # If a target anatomical extent is known and metric scale is still far off, snap scale cleanly
    scaled_ext = max_ext * scale
    if target_extent_m is not None and scaled_ext > 1e-6:
        if scaled_ext > target_extent_m * 3.0 or scaled_ext < target_extent_m * 0.25:
            scale = float(target_extent_m / max_ext)

    norm = pos * scale
    # Center X and Z around 0, ground Y at 0
    n_lo = norm.min(axis=0)
    n_hi = norm.max(axis=0)
    center_xz = 0.5 * (n_lo + n_hi)
    norm[:, 0] -= center_xz[0]
    norm[:, 1] -= n_lo[1]
    norm[:, 2] -= center_xz[2]

    info = {
        "detected_units": detected_units,
        "scale_applied": round(float(scale), 6),
        "axis_convention": "glTF Y-up metres (+Y up, grounded y=0, centered XZ)",
        "source_max_extent": round(max_ext, 4),
        "normalized_bbox_m": [round(float(x), 4) for x in (norm.max(axis=0) - norm.min(axis=0))],
    }
    return norm, info


def compact_decimate_mesh(
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    max_triangles: int = 1500,
) -> tuple[np.ndarray, np.ndarray]:
    """Produce a compact, non-degenerate indexed proxy mesh capped at ``max_triangles``."""
    tris = np.asarray(triangles, dtype=np.int64)
    pos = np.asarray(positions, dtype=np.float64)
    # Drop out-of-range or degenerate triangles
    valid = (tris >= 0).all(axis=1) & (tris < len(pos)).all(axis=1)
    tris = tris[valid]
    if len(tris):
        v0 = pos[tris[:, 0]]
        v1 = pos[tris[:, 1]]
        v2 = pos[tris[:, 2]]
        area2 = np.linalg.norm(np.cross(v1 - v0, v2 - v0), axis=1)
        tris = tris[area2 > 1e-12]

    if len(tris) > max_triangles:
        idx = np.linspace(0, len(tris) - 1, max_triangles, dtype=np.int64)
        tris = tris[idx]

    used = np.unique(tris.ravel())
    remap = np.empty(len(pos), dtype=np.int64)
    remap[used] = np.arange(len(used), dtype=np.int64)
    return pos[used].copy(), remap[tris].copy()


def _select_primary_mesh(pack_dir: Path, mesh_files: list[Path], preferred: str | None) -> Path | None:
    if not mesh_files:
        return None
    if preferred:
        for mf in mesh_files:
            if mf.name == preferred:
                return mf
    # Prefer glTF/GLB, then FBX, then OBJ/STL
    priority = {".gltf": 0, ".glb": 1, ".fbx": 2, ".obj": 3, ".stl": 4}
    return sorted(mesh_files, key=lambda p: (priority.get(p.suffix.lower(), 9), p.name))[0]


def ingest_pack(
    pack_dir: Path,
    *,
    intake_root: Path = DEFAULT_INTAKE_ROOT,
    dry_run: bool = False,
    max_triangles: int = 1500,
) -> PackAudit:
    """Audit or compile one pack directory from ``anthroforge-models``."""
    pack_dir = pack_dir.resolve()
    if not pack_dir.is_dir():
        raise IntakeError(f"pack directory not found: {pack_dir}")

    pack_name = pack_dir.name
    preset = PACK_PRESETS.get(pack_name, {})
    slug = str(preset.get("slug") or slugify_pack_name(pack_name))
    part_id = str(preset.get("part_id") or f"intake.reference.{slug}")

    # Inventory formats & files
    formats_found: dict[str, int] = {}
    mesh_files: list[Path] = []
    unsupported_files: list[str] = []
    chunks_manifests: list[Path] = []

    for f in sorted(pack_dir.rglob("*")):
        if not f.is_file():
            continue
        if f.name.endswith(".CHUNKS.json"):
            chunks_manifests.append(f)
            continue
        if re.search(r"\.chunk\d+$", f.name):
            continue
        ext = f.suffix.lower()
        formats_found[ext or "(none)"] = formats_found.get(ext or "(none)", 0) + 1
        if ext in SUPPORTED_MESH_EXTS:
            mesh_files.append(f)
        elif ext in UNSUPPORTED_SOURCE_EXTS:
            unsupported_files.append(f.relative_to(pack_dir).as_posix())

    license_meta = extract_license_metadata(pack_dir)
    primary = _select_primary_mesh(pack_dir, mesh_files, preset.get("preferred_mesh"))

    audit = PackAudit(
        pack_name=pack_name,
        slug=slug,
        part_id=part_id,
        pack_dir=str(pack_dir),
        formats_found=formats_found,
        supported_mesh_files=[m.relative_to(pack_dir).as_posix() for m in mesh_files],
        unsupported_files=unsupported_files,
        chunk_manifests=[],
        license_metadata=license_meta,
        primary_mesh=primary.relative_to(pack_dir).as_posix() if primary else None,
    )

    with tempfile.TemporaryDirectory(prefix="af_intake_") as tmp:
        staging = Path(tmp)
        for cj in chunks_manifests:
            # Reassemble binary chunks needed for glTF parsing; verify-only for non-mesh chunks (e.g. PSDs)
            is_mesh_bin = cj.name.endswith(".bin.CHUNKS.json") or cj.name.endswith(".glb.CHUNKS.json")
            res = reassemble_chunked_file(
                cj,
                pack_root=pack_dir,
                out_dir=staging if is_mesh_bin else None,
                verify_only=not is_mesh_bin,
            )
            audit.chunk_manifests.append(res.to_dict())

        if primary is None:
            audit.warnings.append("no supported mesh file found in pack")
            return audit

        mesh_data = load_mesh_file(primary, staging_dir=staging, pack_root=pack_dir)
        audit.original_vertices = mesh_data.original_vertices
        audit.original_triangles = mesh_data.original_triangles

        norm_pos, unit_info = normalize_to_yup_meters(
            mesh_data.positions,
            target_extent_m=preset.get("target_extent_m"),
        )
        audit.unit_normalization = unit_info

        comp_pos, comp_tris = compact_decimate_mesh(
            norm_pos, mesh_data.triangles, max_triangles=max_triangles
        )
        audit.compiled_vertices = int(len(comp_pos))
        audit.compiled_triangles = int(len(comp_tris))

        if dry_run:
            return audit

        # Emit normalized compact GLB + core.anatomy-compatible part.json + intake_manifest.json
        out_dir = intake_root / slug
        out_dir.mkdir(parents=True, exist_ok=True)
        lod0_path = out_dir / "lod0.glb"

        # Generate clean spherical/cylindrical UVs in [0.02, 0.98] so write_glb bakes valid TANGENTs
        y_lo, y_hi = float(comp_pos[:, 1].min()), float(comp_pos[:, 1].max())
        v_uv = 0.02 + 0.96 * (comp_pos[:, 1] - y_lo) / max(y_hi - y_lo, 1e-6)
        u_uv = 0.02 + 0.96 * ((np.arctan2(comp_pos[:, 0], comp_pos[:, 2]) + math.pi) / (2.0 * math.pi))
        uvs = np.stack([u_uv, v_uv], axis=1).astype(np.float32)

        write_glb(
            lod0_path,
            comp_pos,
            comp_tris,
            uvs=uvs,
            mesh_name=slug,
            node_name=slug,
            generator="AnthroForge scripts/ingest_models_pack.py",
            convert_frame1=False,
            compute_missing_tangents=True,
            extras={
                "source_pack": pack_name,
                "part_id": part_id,
                "license": license_meta.get("license_type"),
                "unit_normalization": unit_info,
            },
        )
        lod0_sha = sha256_file(lod0_path)
        primary_sha = sha256_file(primary)

        sockets = list(preset.get("sockets") or ["body.reference_base"])
        skin_bones = list(preset.get("skin_bones") or ["Root"])
        part_manifest: dict[str, Any] = {
            "format": "anthroforge.part",
            "version": 1,
            "id": part_id,
            "kind": "anatomy",
            "label": f"{pack_name} (intake proxy)",
            "sockets": sockets,
            "meshes": {
                "lod0": "lod0.glb",
            },
            "skin": {
                "mode": "rigid",
                "bones": skin_bones,
            },
            "plan_fit": {
                "plans": ["plan.biped"],
                "socket_by_plan": {"plan.biped": sockets[0]},
            },
            "provenance": {
                "source_repo": "Kaleaon/anthroforge-models",
                "source_pack": pack_name,
                "source_mesh": mesh_data.source_rel,
                "source_mesh_sha256": primary_sha,
                "lod0_sha256": lod0_sha,
                "license": license_meta,
                "unit_normalization": unit_info,
                "role": preset.get("role", "reference"),
            },
        }
        part_json_path = out_dir / "part.json"
        part_json_path.write_text(json.dumps(part_manifest, indent=2) + "\n", encoding="utf-8")

        # Validate against core/anatomy.py contract immediately
        val_errors = validate_part_manifest(
            part_manifest, source=str(part_json_path), require_mesh_files=True
        )
        if val_errors:
            raise IntakeError(f"{slug}: part.json failed core.anatomy validation: {val_errors}")

        intake_manifest = {
            "format": "anthroforge.intake_manifest",
            "version": 1,
            **audit.to_dict(),
            "artifacts": {
                "part_manifest": "part.json",
                "lod0_glb": "lod0.glb",
                "lod0_bytes": lod0_path.stat().st_size,
                "lod0_sha256": lod0_sha,
                "primary_source_sha256": primary_sha,
            },
        }
        (out_dir / "intake_manifest.json").write_text(
            json.dumps(intake_manifest, indent=2) + "\n", encoding="utf-8"
        )
        _update_intake_index(intake_root)
    return audit


def _update_intake_index(intake_root: Path) -> None:
    entries: list[dict[str, Any]] = []
    for mpath in sorted(intake_root.glob("*/intake_manifest.json")):
        doc = json.loads(mpath.read_text(encoding="utf-8"))
        entries.append({
            "slug": doc["slug"],
            "part_id": doc["part_id"],
            "pack_name": doc["pack_name"],
            "license_type": (doc.get("license") or {}).get("license_type"),
            "original_triangles": doc.get("original_triangles", 0),
            "compiled_triangles": doc.get("compiled_triangles", 0),
            "lod0_sha256": (doc.get("artifacts") or {}).get("lod0_sha256"),
            "manifest": f"{doc['slug']}/part.json",
        })
    index_doc = {
        "format": "anthroforge.intake_index",
        "version": 1,
        "count": len(entries),
        "packs": entries,
    }
    (intake_root / "INDEX.json").write_text(
        json.dumps(index_doc, indent=2) + "\n", encoding="utf-8"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compile or dry-run audit external packs from anthroforge-models into library/intake/."
    )
    parser.add_argument(
        "packs",
        nargs="*",
        help="Pack directory names under --models-root (or absolute paths). Omit with --default-batch.",
    )
    parser.add_argument(
        "--models-root",
        type=Path,
        default=DEFAULT_MODELS_ROOT,
        help="Root directory of Kaleaon/anthroforge-models.",
    )
    parser.add_argument(
        "--intake-root",
        type=Path,
        default=DEFAULT_INTAKE_ROOT,
        help="Output directory for compiled intake packages (default: library/intake).",
    )
    parser.add_argument(
        "--default-batch",
        action="store_true",
        help="Process the 4 priority reference packs (puma, orc_skull, Dragon Model Base, Tiger Parts).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Audit triangle counts, formats, chunk SHA-256s, and license metadata without writing files.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit audit results as JSON.",
    )
    parser.add_argument(
        "--max-tris",
        type=int,
        default=1500,
        help="Maximum triangle count for compiled compact proxy GLB (default: 1500).",
    )
    args = parser.parse_args(argv)

    targets: list[Path] = []
    if args.default_batch:
        targets.extend(args.models_root / name for name in PACK_PRESETS)
    for raw in args.packs:
        p = Path(raw)
        targets.append(p if p.is_absolute() else args.models_root / raw)

    if not targets:
        parser.error("Specify one or more pack names/paths or pass --default-batch.")

    results: list[dict[str, Any]] = []
    for pack_path in targets:
        audit = ingest_pack(
            pack_path,
            intake_root=args.intake_root,
            dry_run=args.dry_run,
            max_triangles=args.max_tris,
        )
        results.append(audit.to_dict())

    if args.as_json:
        print(json.dumps(results, indent=2))
    else:
        mode = "DRY-RUN AUDIT" if args.dry_run else "COMPILED"
        for r in results:
            lic = (r.get("license") or {}).get("license_type", "unknown")
            chunks_ok = sum(1 for c in r.get("chunk_manifests", []) if c.get("verified"))
            chunks_tot = len(r.get("chunk_manifests", []))
            print(
                f"[{mode}] {r['pack_name']} -> {r['slug']} | "
                f"tris: {r['original_triangles']} -> {r['compiled_triangles']} | "
                f"chunks: {chunks_ok}/{chunks_tot} SHA-256 ok | license: {lic}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
