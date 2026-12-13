"""Regression tests for baked Collada shape export and opt-in morphs."""
import importlib.util
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest

PROTOTYPE_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = PROTOTYPE_DIR / "scripts"
DUMPS_DIR = PROTOTYPE_DIR / "dumps"
NS = "{http://www.collada.org/2005/11/COLLADASchema}"


def _load_script(name):
    path = SCRIPTS_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


dump_interchange = _load_script("dump_interchange")
write_dae_mod = _load_script("write_dae")


def _synthesize_interchange_arrays(meta, seed=42):
    """Build deterministic realistic float arrays matching an interchange.json schema."""
    rng = np.random.default_rng(seed)
    arrays = {}
    for mm in meta["meshes"]:
        key = mm["key"]
        n_verts = len(mm["weights"])
        if n_verts == 0 and mm["polys"]:
            n_verts = max(max(p) for p in mm["polys"]) + 1
        base_pos = rng.uniform(-1.5, 1.5, size=(n_verts, 3))
        nrm = rng.normal(size=(n_verts, 3))
        nrm /= np.linalg.norm(nrm, axis=1, keepdims=True) + 1e-12
        uv = rng.uniform(0.0, 1.0, size=(n_verts, 2))
        arrays[f"{key}_pos"] = base_pos
        arrays[f"{key}_nrm"] = nrm
        arrays[f"{key}_uv"] = uv
        for idx, kb in enumerate(mm.get("shape_keys", [])):
            # Distinct non-zero offset per shape key so baking is unmistakably measurable
            delta = np.full((n_verts, 3), (idx + 1) * 0.25, dtype=np.float64)
            arrays[f"{key}_key_{kb['name']}"] = base_pos + delta
    return arrays


def _synthesize_anim_arrays(meta):
    anim_meta = meta.get("animation")
    if not anim_meta:
        return None
    frames = np.asarray(anim_meta["frames"], dtype=np.float64)
    eye = np.eye(4, dtype=np.float64).ravel()
    out = {"frames": frames}
    for b in meta["bones"]:
        out[b["name"]] = np.tile(eye, (len(frames), 1))
    return out


def _read_geom_positions(dae_path, geom_id):
    tree = ET.parse(dae_path)
    root = tree.getroot()
    for g in root.iter(NS + "geometry"):
        if g.get("id") == geom_id:
            for src in g.iter(NS + "source"):
                if src.get("id") == geom_id + "-pos":
                    vals = [float(x) for x in src.find(NS + "float_array").text.split()]
                    return np.asarray(vals, dtype=np.float64).reshape(-1, 3)
    raise AssertionError(f"Geometry {geom_id} not found in {dae_path}")


# ---------------------------------------------------------------------------
# CLI argument parsing
# ---------------------------------------------------------------------------


def test_dump_interchange_parse_args_preserves_positionals():
    args = dump_interchange.parse_args(["in.glb", "out.npz", "out.json", "tex"])
    assert (args.src, args.npz, args.jsonpath, args.texdir) == ("in.glb", "out.npz", "out.json", "tex")
    assert args.include_morphs is False

    args_morph = dump_interchange.parse_args(["in.glb", "out.npz", "out.json", "tex", "--include-morphs"])
    assert args_morph.include_morphs is True


def test_write_dae_parse_args_preserves_positionals_and_flags():
    args = write_dae_mod.parse_args(["in.json", "in.npz", "anim.npz", "out.dae"])
    assert (args.jsonpath, args.npzpath, args.animpath, args.out) == ("in.json", "in.npz", "anim.npz", "out.dae")
    assert args.profile == "sl"
    assert args.include_morphs is False

    args_gen = write_dae_mod.parse_args([
        "in.json", "in.npz", "anim.npz", "out.dae", "--profile", "generic", "--include-morphs"
    ])
    assert args_gen.profile == "generic"
    assert args_gen.include_morphs is True


# ---------------------------------------------------------------------------
# dump_interchange.fold_shape_keys
# ---------------------------------------------------------------------------


def test_fold_shape_keys_bakes_nonzero_positions_and_normals_by_default():
    # Single right triangle in XY plane (normal initially +Z)
    pos_local = np.array([
        [0.0, 0.0, 0.0],
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
    ], dtype=np.float64)
    normals_local = np.array([
        [0.0, 0.0, 1.0],
        [0.0, 0.0, 1.0],
        [0.0, 0.0, 1.0],
    ], dtype=np.float64)
    polys = [[0, 1, 2]]
    rot = np.eye(3, dtype=np.float64)
    translation = np.array([1.0, 2.0, 3.0], dtype=np.float64)

    # Key A tilts vertex 2 up in Z (weight 0.5), Key B is zero, Key C is muted
    key_a_co = pos_local.copy()
    key_a_co[2, 2] = 2.0  # delta = +2.0 in Z -> * 0.5 = +1.0 in Z
    key_b_co = pos_local + 10.0
    key_c_co = pos_local + 20.0

    shape_keys_local = [
        {"name": "tilt_z", "value": 0.5, "co": key_a_co, "relative_co": pos_local, "mute": False},
        {"name": "zero_key", "value": 0.0, "co": key_b_co, "relative_co": pos_local, "mute": False},
        {"name": "muted_key", "value": 1.0, "co": key_c_co, "relative_co": pos_local, "mute": True},
    ]

    pos_w, nrm_w, key_arrays, keys_meta, baked_meta, dropped = dump_interchange.fold_shape_keys(
        pos_local, normals_local, polys, shape_keys_local, rot, translation, include_morphs=False
    )

    expected_pos_local = np.array([
        [0.0, 0.0, 0.0],
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 1.0],
    ], dtype=np.float64)
    np.testing.assert_allclose(pos_w, expected_pos_local + translation, atol=1e-12)

    # Recomputed normal for (1,0,0) x (0,1,1) = (0, -1, 1) / sqrt(2)
    expected_nrm = np.array([0.0, -1.0, 1.0]) / np.sqrt(2.0)
    np.testing.assert_allclose(nrm_w, np.tile(expected_nrm, (3, 1)), atol=1e-12)

    # Per-key .npz arrays and unbaked shape_keys metadata must be omitted
    assert key_arrays == {}
    assert keys_meta == []
    assert baked_meta == [{"name": "tilt_z", "value": 0.5}]
    assert dropped == 3


def test_fold_shape_keys_include_morphs_preserves_basis_and_emits_arrays():
    pos_local = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64)
    normals_local = np.array([[0.0, 0.0, 1.0]] * 3, dtype=np.float64)
    key_co = pos_local + np.array([0.0, 0.0, 1.0])
    rot = np.eye(3, dtype=np.float64)
    translation = np.zeros(3, dtype=np.float64)

    pos_w, nrm_w, key_arrays, keys_meta, baked_meta, dropped = dump_interchange.fold_shape_keys(
        pos_local, normals_local, [[0, 1, 2]],
        [{"name": "lift", "value": 1.0, "co": key_co, "relative_co": pos_local, "mute": False}],
        rot, translation, include_morphs=True,
    )

    np.testing.assert_allclose(pos_w, pos_local, atol=1e-12)
    np.testing.assert_allclose(nrm_w, normals_local, atol=1e-12)
    assert "lift" in key_arrays
    np.testing.assert_allclose(key_arrays["lift"], key_co, atol=1e-12)
    assert keys_meta == [{"name": "lift", "value": 1.0}]
    assert baked_meta == []
    assert dropped == 0


# ---------------------------------------------------------------------------
# write_dae.py + verify_dae.py end-to-end on dumps/interchange.json
# ---------------------------------------------------------------------------


def test_write_dae_default_vs_include_morphs_on_interchange_json(tmp_path):
    json_path = DUMPS_DIR / "interchange.json"
    with open(json_path) as f:
        meta = json.load(f)

    arrays = _synthesize_interchange_arrays(meta)
    npz_path = tmp_path / "interchange.npz"
    np.savez_compressed(npz_path, **arrays)

    anim_arrays = _synthesize_anim_arrays(meta)
    anim_path = tmp_path / "anim_samples.npz"
    np.savez_compressed(anim_path, **anim_arrays)

    default_dae = tmp_path / "default.dae"
    morph_dae = tmp_path / "morphs.dae"
    generic_dae = tmp_path / "generic.dae"

    # Run via CLI to verify 4 positional args + optional flags and stdout report
    res_default = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "write_dae.py"),
         str(json_path), str(npz_path), str(anim_path), str(default_dae)],
        check=True, capture_output=True, text=True,
    )
    assert "DAE WRITTEN" in res_default.stdout
    assert "baked shape keys:" in res_default.stdout
    assert "'baked_nonzero_keys': 3" in res_default.stdout
    assert "'omitted_morph_targets': 12" in res_default.stdout

    res_morph = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "write_dae.py"),
         str(json_path), str(npz_path), str(anim_path), str(morph_dae), "--include-morphs"],
        check=True, capture_output=True, text=True,
    )
    assert "'exported_morph_targets': 12" in res_morph.stdout

    res_generic = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "write_dae.py"),
         str(json_path), str(npz_path), str(anim_path), str(generic_dae), "--profile", "generic"],
        check=True, capture_output=True, text=True,
    )
    assert "export profile: generic include_morphs: False" in res_generic.stdout

    # Check XML geometry and controller counts
    def_root = ET.parse(default_dae).getroot()
    morph_root = ET.parse(morph_dae).getroot()

    def_targets = [g.get("id") for g in def_root.iter(NS + "geometry") if "-target-" in g.get("id", "")]
    morph_targets = [g.get("id") for g in morph_root.iter(NS + "geometry") if "-target-" in g.get("id", "")]
    assert len(def_targets) == 0
    assert len(morph_targets) == 12

    assert len(list(def_root.iter(NS + "morph"))) == 0
    assert len(list(morph_root.iter(NS + "morph"))) == 3

    # Default output should be much smaller than morph-expanded output (~1/3 size)
    assert default_dae.stat().st_size < morph_dae.stat().st_size * 0.5

    # Non-zero shape_key (target_1 == 1.0, delta == +0.5) must deform base geometry in default mode
    baked_pos_0 = _read_geom_positions(default_dae, "geom-_0")
    raw_pos_0 = _read_geom_positions(morph_dae, "geom-_0")
    expected_baked_0 = arrays["mesh0_pos"] + 1.0 * (arrays["mesh0_key_target_1"] - arrays["mesh0_pos"])
    np.testing.assert_allclose(raw_pos_0, arrays["mesh0_pos"], rtol=1e-5, atol=1e-5)
    np.testing.assert_allclose(baked_pos_0, expected_baked_0, rtol=1e-5, atol=1e-5)

    # Verify both outputs with verify_dae.py (pycollada)
    pytest.importorskip("collada")
    dump_default = tmp_path / "verify_default.json"
    dump_morph = tmp_path / "verify_morph.json"
    subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "verify_dae.py"), str(default_dae), str(dump_default)],
        check=True, capture_output=True, text=True,
    )
    subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "verify_dae.py"), str(morph_dae), str(dump_morph)],
        check=True, capture_output=True, text=True,
    )

    vd = json.loads(dump_default.read_text())
    vm = json.loads(dump_morph.read_text())

    assert vd["extra"]["up_axis"] == "Z_UP"
    assert vd["extra"]["unit"] == {"name": "meter", "meter": "1.0"}
    assert vd["armatures"] == vm["armatures"]
    assert vd["actions"] == vm["actions"]
    assert vd["extra"]["pycollada_counts"]["geometries"] == 13
    assert vm["extra"]["pycollada_counts"]["geometries"] == 25
    assert vd["extra"]["pycollada_counts"]["controllers"] == 9
    assert vm["extra"]["pycollada_counts"]["controllers"] == 12

    # Matching vertex, triangle, and weight counts per mesh
    assert len(vd["meshes"]) == len(vm["meshes"])
    for md, mm in zip(vd["meshes"], vm["meshes"]):
        assert md["object"] == mm["object"]
        assert md["verts"] == mm["verts"]
        assert md["polys"] == mm["polys"]
        assert md["vgroup_count"] == mm["vgroup_count"]
        assert md["weighted_verts"] == mm["weighted_verts"]
        assert md["max_influences"] == mm["max_influences"]
        assert md["materials"] == mm["materials"]
        assert md["shape_keys"] == []


def test_write_dae_reports_prebaked_interchange_without_double_baking(tmp_path):
    """Dumps produced by default dump_interchange.py carry baked_shape_keys and no per-key arrays."""
    meta = {
        "bones": [{"name": "root", "parent": None, "rest_world": np.eye(4).ravel().tolist()}],
        "armature_world": np.eye(4).ravel().tolist(),
        "armature_name": "Armature",
        "materials": [{"name": "mat", "color": [0.8, 0.8, 0.8, 1.0], "texture": None}],
        "meshes": [{
            "key": "mesh0",
            "name": "Body",
            "polys": [[0, 1, 2]],
            "poly_mat": [0],
            "weights": [[["root", 1.0]]] * 3,
            "shape_keys": [],
            "baked_shape_keys": [{"name": "Smile", "value": 0.75}],
            "dropped_shape_keys": 5,
            "materials": ["mat"],
            "skinned": True,
            "matrix_world": np.eye(4).ravel().tolist(),
        }],
        "animation": None,
    }
    pos = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64)
    nrm = np.array([[0.0, 0.0, 1.0]] * 3, dtype=np.float64)
    uv = np.zeros((3, 2), dtype=np.float64)

    json_path = tmp_path / "prebaked.json"
    npz_path = tmp_path / "prebaked.npz"
    out_dae = tmp_path / "prebaked.dae"
    json_path.write_text(json.dumps(meta))
    np.savez_compressed(npz_path, mesh0_pos=pos, mesh0_nrm=nrm, mesh0_uv=uv)

    result = write_dae_mod.write_dae(str(json_path), str(npz_path), "", str(out_dae))
    assert result["baked_shape_keys"]["baked_nonzero_keys"] == 1
    assert result["baked_shape_keys"]["omitted_morph_targets"] == 5
    assert result["baked_shape_keys"]["per_mesh"] == {"Body": 1}
    np.testing.assert_allclose(_read_geom_positions(out_dae, "geom-Body"), pos, atol=1e-6)
