"""Canonical GLB v2 I/O, accessor decoding, and glTF node-transform math.

Header/JSON parsing and GLB packing (``read_glb_json``, ``parse_glb_bytes``,
``parse_glb``, ``_pack_glb_prefix``, ``pack_glb``) depend only on the Python
standard library and :class:`core.errors.GeometryError`.  NumPy is imported
lazily inside array-based helpers (``read_glb_accessor``, ``quat_to_mat3``,
``node_local_matrix``, ``compute_world_matrices``) so lightweight callers such
as the MCP server and standalone Blender scripts stay fast and dependency-free.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

from .errors import GeometryError

if TYPE_CHECKING:
    import numpy as np

GLB_MAGIC = b"glTF"
GLB_VERSION = 2
CHUNK_TYPE_JSON = b"JSON"
CHUNK_TYPE_BIN = b"BIN\x00"

_GLTF_COMPONENT_MAP: dict[int, tuple[str, int]] = {
    5120: ("<i1", 1),
    5121: ("<u1", 1),
    5122: ("<i2", 2),
    5123: ("<u2", 2),
    5125: ("<u4", 4),
    5126: ("<f4", 4),
}

_GLTF_TYPE_COUNTS: dict[str, int] = {
    "SCALAR": 1,
    "VEC2": 2,
    "VEC3": 3,
    "VEC4": 4,
    "MAT4": 16,
}


def read_glb_json(path: str | Path) -> dict[str, Any]:
    """Read and parse only the 20-byte GLB header and JSON chunk from *path*.

    Does not read the BIN payload from disk. Raises :class:`GeometryError` on
    invalid magic, unsupported glTF versions, malformed/truncated JSON chunks,
    or non-object JSON roots.
    """
    glb_path = Path(path)
    with glb_path.open("rb") as fh:
        header = fh.read(20)
        if len(header) < 20:
            raise GeometryError(f"{glb_path}: not a valid GLB file")
        magic, version, _total_len, chunk_len, chunk_type = struct.unpack("<4sIII4s", header)
        if magic != GLB_MAGIC:
            raise GeometryError(f"{glb_path}: not a valid GLB file")
        if version != GLB_VERSION:
            raise GeometryError(f"{glb_path}: unsupported glTF version {version}")
        if chunk_type != CHUNK_TYPE_JSON:
            raise GeometryError(f"{glb_path}: malformed JSON chunk")
        raw_json = fh.read(chunk_len)
    if len(raw_json) < chunk_len:
        raise GeometryError(f"{glb_path}: truncated JSON chunk")
    try:
        gltf = json.loads(raw_json.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GeometryError(f"{glb_path}: invalid JSON chunk: {exc}") from exc
    if not isinstance(gltf, dict):
        raise GeometryError(f"{glb_path}: missing JSON chunk")
    return gltf


def parse_glb_bytes(
    raw: bytes | bytearray | memoryview,
    *,
    source: str | Path = "<bytes>",
) -> tuple[dict[str, Any], bytes]:
    """Parse GLB v2 bytes into ``(gltf_json_dict, bin_chunk_bytes)``."""
    data = bytes(raw)
    if len(data) < 20 or data[:4] != GLB_MAGIC:
        raise GeometryError(f"{source}: not a valid GLB file")
    _magic, version, _total_len = struct.unpack_from("<4sII", data, 0)
    if version != GLB_VERSION:
        raise GeometryError(f"{source}: unsupported glTF version {version}")

    offset = 12
    gltf: dict[str, Any] | None = None
    bin_chunk = b""
    first_chunk = True
    while offset + 8 <= len(data):
        clen, ctype = struct.unpack_from("<I4s", data, offset)
        offset += 8
        if offset + clen > len(data):
            raise GeometryError(f"{source}: truncated GLB chunk")
        payload = data[offset:offset + clen]
        offset += clen
        if first_chunk:
            first_chunk = False
            if ctype != CHUNK_TYPE_JSON:
                raise GeometryError(f"{source}: malformed JSON chunk")
            try:
                parsed = json.loads(payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise GeometryError(f"{source}: invalid JSON chunk: {exc}") from exc
            if not isinstance(parsed, dict):
                raise GeometryError(f"{source}: missing JSON chunk")
            gltf = parsed
        elif ctype == CHUNK_TYPE_BIN and not bin_chunk:
            bin_chunk = payload

    if gltf is None:
        raise GeometryError(f"{source}: missing JSON chunk")
    return gltf, bin_chunk


def parse_glb(path: str | Path) -> tuple[dict[str, Any], bytes]:
    """Read and parse a ``.glb`` file from disk into ``(gltf_dict, bin_bytes)``."""
    glb_path = Path(path)
    return parse_glb_bytes(glb_path.read_bytes(), source=glb_path)


def _pack_glb_prefix(gltf: dict[str, Any], bin_byte_length: int) -> bytes:
    """Build the 4-byte-aligned GLB v2 header, JSON chunk, and BIN chunk header."""
    raw_json = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    json_pad = b" " * (-len(raw_json) % 4)
    json_len = len(raw_json) + len(json_pad)
    total = 12 + 8 + json_len + 8 + bin_byte_length
    return b"".join((
        struct.pack("<4sII", GLB_MAGIC, GLB_VERSION, total),
        struct.pack("<I4s", json_len, CHUNK_TYPE_JSON),
        raw_json,
        json_pad,
        struct.pack("<I4s", bin_byte_length, CHUNK_TYPE_BIN),
    ))


def pack_glb(gltf: dict[str, Any], bin_blob: bytes | bytearray | memoryview) -> bytes:
    """Pack a glTF 2.0 JSON dict and BIN payload into 4-byte-aligned GLB bytes."""
    bin_bytes = bytes(bin_blob)
    bin_pad = b"\x00" * (-len(bin_bytes) % 4)
    bin_len = len(bin_bytes) + len(bin_pad)
    return b"".join((_pack_glb_prefix(gltf, bin_len), bin_bytes, bin_pad))


def read_glb_accessor(
    gltf: dict[str, Any],
    blob: bytes | bytearray | memoryview,
    acc_idx: int,
) -> np.ndarray:
    """Decode a glTF accessor (including interleaved ``byteStride`` views)."""
    import numpy as np

    acc = gltf["accessors"][acc_idx]
    bv = gltf["bufferViews"][acc["bufferView"]]
    dtype_str, bpc = _GLTF_COMPONENT_MAP[acc["componentType"]]
    ncomp = _GLTF_TYPE_COUNTS[acc["type"]]
    count = int(acc["count"])
    if count == 0:
        shape = (0, ncomp) if ncomp > 1 else (0,)
        return np.empty(shape, dtype=dtype_str)

    elem_bytes = bpc * ncomp
    stride = int(bv.get("byteStride") or elem_bytes)
    offset = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    if stride == elem_bytes:
        arr = np.frombuffer(blob, dtype=dtype_str, count=count * ncomp, offset=offset)
        return arr.reshape(count, ncomp).copy() if ncomp > 1 else arr.copy()

    raw = np.frombuffer(
        blob,
        dtype=np.uint8,
        count=(count - 1) * stride + elem_bytes,
        offset=offset,
    )
    rows = np.lib.stride_tricks.as_strided(
        raw,
        shape=(count, elem_bytes),
        strides=(stride, 1),
    ).copy()
    arr = np.frombuffer(rows.tobytes(), dtype=dtype_str)
    return arr.reshape(count, ncomp).copy() if ncomp > 1 else arr.copy()


def quat_to_mat3(q: Sequence[float]) -> np.ndarray:
    """Convert a glTF ``[x, y, z, w]`` quaternion to a 3x3 float64 rotation matrix."""
    import numpy as np

    x, y, z, w = (float(q[0]), float(q[1]), float(q[2]), float(q[3]))
    return np.array(
        [
            [1.0 - 2.0 * (y * y + z * z), 2.0 * (x * y - z * w), 2.0 * (x * z + y * w)],
            [2.0 * (x * y + z * w), 1.0 - 2.0 * (x * x + z * z), 2.0 * (y * z - x * w)],
            [2.0 * (x * z - y * w), 2.0 * (y * z + x * w), 1.0 - 2.0 * (x * x + y * y)],
        ],
        dtype=np.float64,
    )


def node_local_matrix(node: dict[str, Any]) -> np.ndarray:
    """Compute the 4x4 float64 local transform matrix of a glTF node."""
    import numpy as np

    if "matrix" in node:
        return np.asarray(node["matrix"], dtype=np.float64).reshape((4, 4), order="F")
    m = np.eye(4, dtype=np.float64)
    r = quat_to_mat3(node.get("rotation", (0.0, 0.0, 0.0, 1.0)))
    s = np.asarray(node.get("scale", (1.0, 1.0, 1.0)), dtype=np.float64)
    m[:3, :3] = r * s[None, :]
    m[:3, 3] = np.asarray(node.get("translation", (0.0, 0.0, 0.0)), dtype=np.float64)
    return m


def compute_world_matrices(gltf: dict[str, Any]) -> dict[int, np.ndarray]:
    """Compute world-space 4x4 float64 transform matrices for every glTF node."""
    import numpy as np

    nodes = gltf.get("nodes", [])
    parent_map: dict[int, int] = {}
    for idx, node in enumerate(nodes):
        for child in node.get("children", ()):
            parent_map[int(child)] = idx

    world: dict[int, np.ndarray] = {}

    def walk(ni: int, parent_m: np.ndarray) -> None:
        if ni in world:
            return
        m = parent_m @ node_local_matrix(nodes[ni])
        world[ni] = m
        for child in nodes[ni].get("children", ()):
            walk(int(child), m)

    eye = np.eye(4, dtype=np.float64)
    for scene in gltf.get("scenes", ()):
        for root_ni in scene.get("nodes", ()):
            if int(root_ni) not in parent_map:
                walk(int(root_ni), eye)
    for ni in range(len(nodes)):
        if ni not in world and ni not in parent_map:
            walk(ni, eye)
    for ni in range(len(nodes)):
        if ni not in world:
            walk(ni, eye)
    return world
