"""Unit tests for the shared pure-Python ``anthroforge-v2/body_machinery`` package
and ``.target`` / coupling-validation consolidation across ``anthroforge-v2``.
"""

from __future__ import annotations

import io
import subprocess
import sys
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import numpy as np
import pytest

APP = Path(__file__).resolve().parent.parent
WS = APP.parent
V2 = WS / "anthroforge-v2"
BARA_SCRIPTS = V2 / "bara-proof" / "scripts"
KALEAON_HEAD_SCRIPTS = V2 / "characters" / "kaleaon-head" / "scripts"

for _p in (str(V2), str(BARA_SCRIPTS), str(KALEAON_HEAD_SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import body_machinery as bm  # noqa: E402
from core.bases import BaseRegistry  # noqa: E402
from core.geometry import count_flips, face_normals, parse_target, write_target  # noqa: E402


@pytest.fixture(scope="module")
def hm08():
    return BaseRegistry(APP / "library" / "bases").load("makehuman_hm08")


def test_body_machinery_import_has_zero_side_effects():
    """Importing ``body_machinery`` and every submodule performs zero data file
    reads, zero mesh computations, and zero stdout/stderr prints."""
    probe = (
        "import builtins, io, sys\n"
        f"sys.path.insert(0, {str(V2)!r})\n"
        "real_open = builtins.open\n"
        "opened = []\n"
        "def guarded_open(file, *a, **kw):\n"
        "    s = str(file)\n"
        "    if not s.endswith(('.py', '.pyc')):\n"
        "        opened.append(s)\n"
        "    return real_open(file, *a, **kw)\n"
        "builtins.open = guarded_open\n"
        "import body_machinery\n"
        "from body_machinery import axes, labels, loops, osd, repair, transfer\n"
        "assert opened == [], f'unexpected file reads on import: {opened}'\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout == ""
    assert proc.stderr == ""

    # Verify numpy-only operation (no scipy required, matching CI & Blender Python).
    no_scipy_probe = (
        "import sys, numpy as np\n"
        f"sys.path.insert(0, {str(V2)!r})\n"
        "sys.modules['scipy'] = None\n"
        "sys.modules['scipy.spatial'] = None\n"
        "import body_machinery as bm\n"
        "P = np.array([[0.,0.,0.],[1.,0.,0.],[0.,1.,0.],[1.,1.,0.]])\n"
        "F = np.array([[0,1,2],[1,3,2]])\n"
        "cp, dd = bm.ParamSurface(P, F).closest(np.array([[0.25,0.25,0.5]]), k=4)\n"
        "assert np.allclose(cp[0], [0.25, 0.25, 0.0]) and np.isclose(dd[0], 0.5)\n"
    )
    subprocess.run([sys.executable, "-c", no_scipy_probe], check=True)


def test_torso_params_default_arguments_resolve_cleanly(hm08):
    """``torso_params(pos)`` resolves ``crotch_of`` and ``neck_base`` without
    ``NameError`` and matches explicit ``torso_cylindrical``."""
    pos = hm08.positions[: bm.BODY_END]
    buf = io.StringIO()
    with redirect_stdout(buf):
        h, theta, r, ax, crotch, neck, length = bm.torso_params(pos)
    assert "chest" in buf.getvalue() and "neck base" in buf.getvalue()
    assert -0.25 < crotch < 0.05
    assert 0.40 < neck < 0.75
    assert length == pytest.approx(neck - crotch)
    assert length > 0.50

    # Silent mode produces identical arrays with zero console output.
    buf_silent = io.StringIO()
    with redirect_stdout(buf_silent):
        h2, theta2, r2, ax2, crotch2, neck2, length2 = bm.torso_params(
            pos, verbose=False
        )
    assert buf_silent.getvalue() == ""
    assert np.allclose(h, h2)
    assert np.allclose(theta, theta2)
    assert np.allclose(r, r2)
    assert np.allclose(ax, ax2)
    assert (crotch2, neck2, length2) == pytest.approx((crotch, neck, length))

    # Matches explicit compute_axis + torso_cylindrical convention.
    ctr, axis = bm.compute_axis(pos)
    hc, thc, axc, rc = bm.torso_cylindrical(pos, ctr, axis, crotch, neck)
    assert np.allclose(h, hc)
    assert np.allclose(theta, thc)
    assert np.allclose(ax, axc)
    assert np.allclose(r, rc)

    # Front midline (+y, x == axis_x) maps to theta == 0.
    mid_z = 0.5 * (crotch + neck)
    ax_mid = bm.axis_at(ctr, axis, np.array([mid_z]))[0]
    front_pt = np.array([[ax_mid[0], ax_mid[1] + 0.15, mid_z]])
    _, th_front, _, _ = bm.torso_cylindrical(front_pt, ctr, axis, crotch, neck)
    assert th_front[0] == pytest.approx(0.0, abs=1e-12)


def test_neck_base_log_modes_and_interpolation_helpers(hm08):
    pos = hm08.positions[: bm.BODY_END]
    ctr, axis = bm.compute_axis(pos)
    crotch = bm.crotch_of(pos)

    out_chest = io.StringIO()
    with redirect_stdout(out_chest):
        n1 = bm.neck_base(pos, ctr, axis, crotch, "hm08", log_mode="chest")
    assert "hm08: chest" in out_chest.getvalue()

    out_neck = io.StringIO()
    with redirect_stdout(out_neck):
        n2 = bm.neck_base(pos, ctr, axis, crotch, "hm08", log_mode="neck")
    assert out_neck.getvalue().strip().startswith("hm08: neck base")

    out_none = io.StringIO()
    with redirect_stdout(out_none):
        n3 = bm.neck_base(pos, ctr, axis, crotch, "hm08", log_mode=None)
    assert out_none.getvalue() == ""
    assert n1 == pytest.approx(n2) == pytest.approx(n3)

    with pytest.raises(ValueError, match="unknown neck_base log_mode"):
        bm.neck_base(pos, ctr, axis, crotch, "hm08", log_mode="invalid")

    # sstep, smoothstep, cosfade, axis_at_3d
    xs = np.array([-0.5, 0.0, 0.5, 1.0, 1.5])
    assert np.allclose(bm.sstep(xs, 0.0, 1.0), bm.smoothstep(0.0, 1.0, xs))
    cf = bm.cosfade(0.0, 1.0, xs)
    assert cf[0] == pytest.approx(1.0) and cf[-1] == pytest.approx(0.0)
    assert cf[2] == pytest.approx(0.5)
    p3 = bm.axis_at_3d(ctr, axis, float(ctr[10]))
    assert p3.shape == (3,) and p3[2] == pytest.approx(ctr[10])


def test_hi_diff_warning_discipline_and_osd_helpers(tmp_path):
    blocks = {
        "HIMBO - BodyBig": {
            "indices": np.array([1, 3]),
            "diffs": np.array([[1.0, 2.0, 3.0], [-1.0, 0.0, 0.5]]),
        }
    }
    missed: set[str] = set()
    err = io.StringIO()
    with redirect_stderr(err):
        d_ok = bm.hi_diff(blocks, 5, "Big", warn_missing=True, missed=missed)
        d_miss1 = bm.hi_diff(blocks, 5, "Nope", warn_missing=True, missed=missed)
        d_miss2 = bm.hi_diff(blocks, 5, "Nope", warn_missing=True, missed=missed)
    assert d_ok[1] == pytest.approx([1.0, 2.0, 3.0])
    assert not d_miss1.any() and not d_miss2.any()
    assert missed == {"Nope"}
    # Warning emitted once when tracked via `missed`.
    assert err.getvalue().count("WARNING: hi_diff('Nope')") == 1

    # Silent mode emits no stderr warning.
    err_silent = io.StringIO()
    with redirect_stderr(err_silent):
        d_silent = bm.hi_diff(blocks, 5, "StillNope", warn_missing=False)
    assert not d_silent.any()
    assert err_silent.getvalue() == ""

    comp = bm.compose_osd(
        blocks, 5, {"Big": 2.0, "Missing": 1.0}, scale=0.5, warn_missing=False
    )
    assert comp[1] == pytest.approx([1.0, 2.0, 3.0])

    # extract_base_positions on a synthetic 32-byte f32 vertex stream.
    rng = np.random.default_rng(42)
    n_syn = 120
    rec = np.zeros((n_syn, 8), dtype="<f4")
    rec[:, 0] = rng.uniform(-10.0, 10.0, n_syn)
    rec[:, 1] = rng.uniform(-8.0, 8.0, n_syn)
    rec[:, 2] = np.linspace(0.1, 120.0, n_syn)
    buf = b"\x00\x00" + rec.tobytes() + b"\x00" * 64
    extracted = bm.extract_base_positions(buf, expect_min_verts=100)
    assert extracted is not None and extracted.shape == (n_syn, 3)
    assert np.allclose(extracted, rec[:, :3], atol=1e-5)

    # dense_from_osd with custom loader and isolated tmp_path.
    tmp_osd = tmp_path / "sample.osd"
    D, bname, names = bm.dense_from_osd(
        b"OSD\x00",
        4,
        "Muscle",
        lambda p: {
            "blocks": [
                {
                    "name": "BodyMuscle",
                    "indices": np.array([2]),
                    "diffs": np.array([[0.5, -0.5, 1.0]]),
                }
            ]
        },
        tmp_path=str(tmp_osd),
    )
    assert bname == "BodyMuscle" and names == ["BodyMuscle"]
    assert D[2] == pytest.approx([0.5, -0.5, 1.0])

    # align_macro_base and load_mpfb_base_obj.
    raw = np.array([[0.0, 0.0, 0.0], [2.0, 4.0, 6.0], [9.0, 9.0, 9.0]])
    mac = np.array([[10.0, 20.0, 30.0], [20.0, 40.0, 60.0]])
    aligned = bm.align_macro_base(raw, mac, body_end=2)
    assert np.allclose(aligned[:2], raw[:2])
    assert np.allclose(aligned[2], [9.0, 9.0, 9.0])

    zpath = tmp_path / "mpfb2.zip"
    obj_txt = (
        "v 1.0 2.0 3.0\n"
        "v 4.0 5.0 6.0\n"
        "v 7.0 8.0 9.0\n"
        "v 10.0 11.0 12.0\n"
        "f 1/1 2/2 3/3 4/4\n"
    )
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("mpfb/data/3dobjs/base.obj", obj_txt)
    V, F, Fb = bm.load_mpfb_base_obj(zpath, with_first_tri_faces=True, body_end=3)
    assert V[0] == pytest.approx([0.1, 0.3, 0.2])
    assert F.shape == (1, 3) and len(Fb) == 1
    Vp, polys = bm.load_mpfb_base_obj(zpath, with_poly_faces=True)
    assert np.allclose(Vp, V) and polys == [[0, 1, 2, 3]]


def test_labels_region_weights_w3_and_limb_extraction(hm08):
    pos = hm08.positions
    tris = hm08.triangles
    body_mask = np.arange(len(pos)) < bm.BODY_END
    h, _th, r, _ax, crotch, neck, _L = bm.torso_params(
        pos[: bm.BODY_END], verbose=False
    )
    h_full, _, r_full, _, _, _, _ = bm.torso_params(
        pos, crotch, neck, verbose=False
    )
    lab = bm.label_mesh(pos, crotch, neck, body_mask=body_mask)
    assert set(lab["lm"].keys()) == {"armR", "armL", "legR", "legL"}

    for kind in ("arm", "leg"):
        for sname in ("R", "L"):
            ch = bm.chain_of(lab, kind, sname)
            assert ch is not None
            segs, ref, _lm = ch
            t, phi, rdir, ah, seg_len, rl = bm.seg_params(
                pos[:100], segs[0][0], segs[0][1], ref
            )
            assert seg_len > 0.1
            assert t.shape == phi.shape == rl.shape == (100,)
            assert rdir.shape == (100, 3) and ah.shape == (3,)

    w_torso = bm.sstep(h_full, -0.05, 0.05) * (1.0 - bm.sstep(h_full, 1.0, 1.1))
    w_torso[~body_mask] = 0.0
    W3, edges = bm.region_weights_w3(
        pos, lab, h_full, r_full, w_torso, tris, body_end=bm.BODY_END, verbose=False
    )
    assert W3.shape == (len(pos), 3)
    sup = W3.sum(axis=1) > 0
    assert sup[: bm.BODY_END].sum() > 10000
    assert np.allclose(W3[sup].sum(axis=1), 1.0, atol=1e-6)

    torso_f = np.ones((len(pos), 3))
    limb_f = {
        ("arm", "R"): np.ones((len(pos), 3)),
        ("leg", "R"): np.ones((len(pos), 3)),
    }
    blended = bm.blend_regions(torso_f, limb_f, W3)
    assert blended.shape == (len(pos), 3)
    assert np.isfinite(blended).all()

    limbs = bm.extract_limbs(pos[: bm.BODY_END], verbose=False)
    assert set(limbs.keys()) == {"arm_R", "arm_L", "leg_R", "leg_L"}
    s, dist, phi, er, adir = bm.limb_params(pos[:200], limbs["arm_R"])
    assert s.shape == dist.shape == phi.shape == (200,)
    assert er.shape == adir.shape == (200, 3)


def test_transfer_and_param_surface_helpers():
    rng = np.random.default_rng(7)
    sa = rng.uniform(0.0, 1.0, 60)
    sb = rng.uniform(-1.0, 1.0, 60)
    v1 = 0.02 * np.sin(sa * np.pi)
    v2 = 0.01 * np.cos(sb * np.pi)
    o1, o2 = bm.pair_field(sa, sb, v1, v2, sa[:10], sb[:10], 0.08, 0.12)
    assert np.allclose(o1, v1[:10], atol=5e-3)
    assert np.allclose(o2, v2[:10], atol=5e-3)

    cv = bm.pair_cv(sa, sb, v1, v2, 0.08, 0.12)
    assert cv is not None and cv["n"] >= 40 and cv["median_cm"] < 0.2

    tris = bm.tri_list([[0, 1, 2, 3], [0, 2, 4]])
    assert tris.shape == (3, 3)

    P = np.array(
        [
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [1.0, 1.0, 0.0],
        ]
    )
    F = np.array([[0, 1, 2], [1, 3, 2]])
    surf = bm.ParamSurface(P, F)
    Q = np.array([[0.25, 0.25, 0.5], [2.0, 0.5, 0.0]])
    cp, dd = surf.closest(Q, k=4)
    assert cp[0] == pytest.approx([0.25, 0.25, 0.0])
    assert dd[0] == pytest.approx(0.5)
    assert cp[1] == pytest.approx([1.0, 0.5, 0.0])
    assert dd[1] == pytest.approx(1.0)


def test_repair_slope_limit_and_quantise_helpers():
    # Simple planar 2-triangle mesh where pushing vertex 0 across edge 1-2 flips face 0.
    pos = np.array(
        [
            [0.0, 0.0, 0.0],
            [0.1, 0.0, 0.0],
            [0.0, 0.1, 0.0],
            [0.1, 0.1, 0.0],
        ]
    )
    faces = np.array([[0, 1, 2], [1, 3, 2]])
    edges = bm.body_edges(faces)
    assert edges.shape == (5, 2)
    assert set(bm.neighbours_of(np.array([0]), edges).tolist()) == {0, 1, 2}

    bad_delta = np.array([[0.12, 0.12, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]])
    nf_strict, min_dot = bm.fold_stats(pos, faces, bad_delta, flip_tol=0.0)
    nf_tol, _ = bm.fold_stats(pos, faces, bad_delta, flip_tol=-1e-12)
    assert nf_strict == 1 and nf_tol == 1 and min_dot < -0.9
    cos, ok = bm.cos_fold_stats(pos, bad_delta, faces)
    assert ok.all() and cos[0] == pytest.approx(-1.0)

    rep, att, traj = bm.repair(
        bad_delta,
        [(pos, np.zeros_like(pos))],
        "unit",
        faces=faces,
        edges=edges,
        ref_pos=pos,
        kappa=10.0,
        verbose=False,
    )
    assert bm.fold_stats(pos, faces, rep, flip_tol=-1e-12)[0] == 0
    assert att[0] < 1.0 and traj[0] > 0

    inc_rep, _, _ = bm.repair_inc(
        np.zeros_like(pos),
        bad_delta,
        "unit_inc",
        bases=[(pos, "base")],
        faces=faces,
        edges=edges,
        ref_pos=pos,
        kappa=10.0,
        verbose=False,
    )
    assert bm.fold_stats(pos, faces, inc_rep, flip_tol=-1e-12)[0] == 0

    supp = np.array([True, True, True, False])
    Ds_in = np.array([[0.2, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.05, 0.0, 0.0]])
    Ds_lim, iters = bm.slope_limit_iter(Ds_in, edges, pos, kappa=0.55, supp_mask=supp)
    assert iters > 0
    assert np.allclose(Ds_lim[3], 0.0)

    q = bm.quantise(np.array([[0.01234, 0.05678, -0.09123]]))
    dq = bm.dequantise(q)
    assert dq[0] == pytest.approx([0.0123, 0.0568, -0.0912])


def test_loops_volume_girths_and_grade(hm08):
    # Closed unit cube [0, 1]^3: volume = 1.0 m^3, horizontal slice perimeter = 4.0 m.
    cube_v = np.array(
        [
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [1.0, 1.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 0.0, 1.0],
            [1.0, 0.0, 1.0],
            [1.0, 1.0, 1.0],
            [0.0, 1.0, 1.0],
        ]
    )
    cube_f = np.array(
        [
            [0, 2, 1], [0, 3, 2],
            [4, 5, 6], [4, 6, 7],
            [0, 1, 5], [0, 5, 4],
            [2, 3, 7], [2, 7, 6],
            [1, 2, 6], [1, 6, 5],
            [3, 0, 4], [3, 4, 7],
        ]
    )
    assert bm.mesh_volume(cube_v, cube_f) == pytest.approx(1.0)
    loops = bm.plane_loops(cube_v, cube_f, np.array([0.0, 0.0, 1.0]), np.array([0.0, 0.0, 0.5]))
    assert len(loops) == 1
    assert bm.loop_perim(loops[0]) == pytest.approx(4.0)
    assert bm.girth_ellipse(2.0, 2.0) == pytest.approx(2.0 * np.pi, rel=1e-4)
    assert bm.band(1.2, 1.0, 1.5) == "PASS"
    assert bm.band(1.8, 1.0, 1.5) == "miss"

    # Real hm08 scorecard via pure `grade` and `girths`.
    pos = hm08.positions
    faces_b = hm08.triangles[hm08.body_face_mask]
    h_mh, th_mh, _r, _ax, crotch, neck, L_mh = bm.torso_params(
        pos[: bm.BODY_END], verbose=False
    )
    h_full, th_full, _, _, _, _, _ = bm.torso_params(pos, crotch, neck, verbose=False)
    lab = bm.label_mesh(
        pos, crotch, neck, body_mask=np.arange(len(pos)) < bm.BODY_END
    )
    g_no_hip = bm.girths(pos, crotch, neck, 0.35, include_hip=False)
    g_hip = bm.girths(pos, crotch, neck, 0.35, include_hip=True)
    assert "hip" not in g_no_hip and "hip" in g_hip
    assert g_no_hip["chest"] > 0.7

    sm = bm.side_mass(np.ones_like(pos) * 0.01, h_full, th_full)
    assert "chest" in sm and "belly" in sm

    sr = bm.slice_ratio(pos, faces_b, crotch, L_mh, float(pos[hm08.navel, 2]))
    assert 1.0 < sr < 1.8

    score = bm.grade(
        pos,
        lab,
        faces_b=faces_b,
        mh_crotch=crotch,
        mh_neck=neck,
        mh_pos_mac=pos,
        navel_mh=hm08.navel,
        h_mh=h_full,
    )
    assert score["height_m"] == pytest.approx(1.69, abs=0.05)
    assert score["M4_chest_waist"] == pytest.approx(sr)


def test_coupling_validation_module_import_is_pure():
    """Importing ``build_coupling_validation`` does not run the build pipeline
    and exposes ``load_coupling_validation_context``."""
    out = io.StringIO()
    with redirect_stdout(out):
        import build_coupling_validation as bcv
    assert out.getvalue() == ""
    assert callable(bcv.load_coupling_validation_context)


def test_kaleaon_io_consolidates_dihedral_fold_stats():
    """``kaleaon_io.fold_stats`` computes both unsplit diagnostic and cage-split
    dihedral fold statistics without requiring ``bpy``."""
    import kaleaon_io

    class _FakePoly:
        def __init__(self, vertices):
            self.vertices = vertices

    class _FakeVerts:
        def __init__(self, coords: np.ndarray):
            self._coords = np.asarray(coords, dtype=np.float64)

        def __len__(self):
            return len(self._coords)

        def foreach_get(self, attr: str, out: np.ndarray):
            assert attr == "co"
            out[:] = self._coords.ravel()

    class _FakeMesh:
        def __init__(self, coords: np.ndarray, polys: list[list[int]]):
            self.vertices = _FakeVerts(coords)
            self.polygons = [_FakePoly(p) for p in polys]

    class _FakeObj:
        def __init__(self, coords: np.ndarray, polys: list[list[int]]):
            self.matrix_world = np.eye(4)
            self.data = _FakeMesh(coords, polys)

    # Two planar adjacent quads sharing edge (1, 2): dihedral dot == +1.0 -> 0 flips.
    pos = np.array(
        [
            [-1.0, 0.0, 0.0],
            [0.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [-1.0, 1.0, 0.0],
            [1.0, 0.0, 0.0],
            [1.0, 1.0, 0.0],
        ]
    )
    quads = [[0, 1, 2, 3], [1, 4, 5, 2]]
    fs_ok = kaleaon_io.fold_stats(_FakeObj(pos, quads))
    assert fs_ok["n_below_0"] == 0
    assert fs_ok["min_dot"] == pytest.approx(1.0)

    # Fold the right quad sharply back over the left quad -> interior edge dot < -0.5.
    folded = pos.copy()
    folded[4] = [-0.8, 0.0, 0.05]
    folded[5] = [-0.8, 1.0, 0.05]
    fs_fold = kaleaon_io.fold_stats(_FakeObj(folded, quads))
    assert fs_fold["n_below_0"] >= 1
    assert fs_fold["min_dot"] < -0.5

    # Cage-split mode (stage3_basefold / stage3_tissue convention).
    fs_ext = kaleaon_io.fold_stats(
        _FakeObj(folded, quads), cage_idx=[], include_worst=True
    )
    assert fs_ext["exterior_below_0.01"] >= 1
    assert fs_ext["cage_pairs"] == 0
    assert len(fs_ext["exterior_worst"]) >= 1

    fs_caged = kaleaon_io.fold_stats(
        _FakeObj(folded, quads), cage_idx=[1, 4, 5, 2], include_worst=True
    )
    assert fs_caged["cage_below_0.01"] >= 1


def test_shipped_v2_targets_parse_and_roundtrip_via_core_geometry(tmp_path):
    """Representative shipped ``.target`` files across ``bara-proof``,
    ``first-proof``, ``masculine-base``, ``hyper``, and ``characters`` parse
    via ``core.geometry.parse_target`` and round-trip cleanly via
    ``core.geometry.write_target``."""
    candidates = [
        V2 / "bara-proof" / "body.muscle.target",
        V2 / "first-proof" / "body.belly.protrusion.target",
        V2 / "masculine-base" / "body.belly.protrusion.target",
        V2 / "hyper" / "body.belly.protrusion.hyper2.target",
        V2 / "characters" / "brand" / "targets" / "body.muscle.target",
        V2 / "characters" / "jorge" / "targets" / "body.jorge.target",
        V2 / "characters" / "pyn" / "targets" / "body.pyn.target",
        V2 / "characters" / "sen" / "targets" / "body.muscle.target",
    ]
    existing = [p for p in candidates if p.is_file()]
    assert len(existing) == len(candidates)
    for idx, src in enumerate(existing):
        field = parse_target(src, bm.HM08_N_VERTS)
        assert field.shape == (bm.HM08_N_VERTS, 3)
        dst = tmp_path / f"{idx}_{src.name}"
        n_written = write_target(dst, field, f"roundtrip {src.name}")
        assert n_written > 0
        reparsed = parse_target(dst, bm.HM08_N_VERTS)
        assert np.allclose(reparsed, field, atol=1e-4)

    # Also verify core.geometry.face_normals + count_flips work cleanly.
    tri_pos = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    tris = np.array([[0, 1, 2]])
    assert face_normals(tri_pos, tris)[0] == pytest.approx([0.0, 0.0, 1.0])
    assert count_flips(tri_pos, tri_pos, tris) == 0


def test_region_weights_w3_and_grade_match_committed_bara_proof_artifacts():
    """Verify bit/float64 parity of ``region_weights_w3`` and ``grade`` against
    committed ``bara_fields.npz`` and ``qa_numbers_bara.json`` artifacts."""
    import json

    mh_pos = np.load(V2 / "hyper" / "work" / "proof_states.npz")["base"].astype(
        np.float64
    )
    mac = np.load(V2 / "first-proof" / "work" / "mh_macro_base.npz")["pos_canonical_m"]
    mh_pos_mac = bm.align_macro_base(mh_pos, mac, body_end=bm.BODY_END)

    corr = np.load(V2 / "first-proof" / "work" / "correspondence.npz")
    mh_crotch, mh_neck = [float(x) for x in corr["mh_landmarks"]]
    navel_mh = int(corr["navel_mh"])
    mh_tris = corr["mh_tris"]
    faces_b = mh_tris[np.all(mh_tris < bm.BODY_END, axis=1)]
    w_torso_v4 = np.load(V2 / "first-proof" / "work" / "belly_v4.npz")[
        "torso_weight"
    ].astype(np.float64)

    body_mask = np.zeros(len(mh_pos), bool)
    body_mask[: bm.BODY_END] = True
    mh_lab = bm.label_mesh(mh_pos_mac, mh_crotch, mh_neck, body_mask)
    h_mh, _, r_mh, _, _, _, _ = bm.torso_params(
        mh_pos_mac, mh_crotch, mh_neck, "hm08", verbose=False
    )

    W3, _ = bm.region_weights_w3(
        mh_pos_mac,
        mh_lab,
        h_mh,
        r_mh,
        w_torso_v4,
        mh_tris,
        body_end=bm.BODY_END,
        verbose=False,
    )
    bf = np.load(V2 / "bara-proof" / "work" / "bara_fields.npz")
    assert np.allclose(W3, bf["region_weights"], atol=1e-12)

    score_base = bm.grade(
        mh_pos_mac,
        mh_lab,
        faces_b=faces_b,
        mh_crotch=mh_crotch,
        mh_neck=mh_neck,
        mh_pos_mac=mh_pos_mac,
        navel_mh=navel_mh,
        h_mh=h_mh,
        body_end=bm.BODY_END,
    )
    qa_bara = json.loads(
        (V2 / "bara-proof" / "work" / "qa_numbers_bara.json").read_text(
            encoding="utf-8"
        )
    )
    for key, ref_val in qa_bara["grades"]["base"].items():
        if isinstance(ref_val, (int, float)) and key in score_base:
            assert score_base[key] == pytest.approx(ref_val, abs=1e-9)


def test_body_machinery_extracted_helpers_rough_belly_field_residuals():
    """Unit tests for ``_rough``, ``belly_mask``, ``field_eval``, and
    ``shipped_residuals`` extracted into ``body_machinery``."""
    # _rough: < 6 points -> nan; flat profile == 0 mm < jagged profile
    assert np.isnan(bm._rough(np.zeros(5), np.ones(5, dtype=bool)))
    smooth = np.full(32, 0.05)
    jagged = smooth.copy()
    jagged[::2] += 0.005
    used = np.ones(32, dtype=bool)
    r_smooth = bm._rough(smooth, used)
    r_jagged = bm._rough(jagged, used)
    assert r_smooth == pytest.approx(0.0, abs=1e-12)
    assert r_jagged > 1.5

    # belly_mask: 1.0 at navel / inner core, 0.0 outside r = 0.35 * L
    L = 0.6
    h_star = 0.35
    hv = np.array([h_star, h_star + 0.05, h_star + 0.30, h_star + 0.60])
    thv = np.zeros_like(hv)
    rv = np.full_like(hv, 0.15)
    w = bm.belly_mask(hv, thv, rv, L, h_star)
    assert w[0] == pytest.approx(1.0)
    assert w[1] == pytest.approx(1.0)
    assert 0.0 < w[2] < 1.0
    assert w[3] == pytest.approx(0.0)

    # field_eval: constant field recovery + explicit subset idx
    H = np.linspace(0.0, 1.0, 25)
    TH = np.linspace(0.0, 0.5, 25)
    DR = np.full(25, 0.03)
    DZ = np.full(25, -0.02)
    arc = lambda t, h: t * 0.18
    dr_q, dz_q = bm.field_eval(
        np.array([0.2, 0.5, 0.8]),
        np.array([0.1, -0.2, 0.3]),
        H=H,
        TH=TH,
        DR=DR,
        DZ=DZ,
        SIG_H=0.08,
        SIG_A=0.05,
        arc=arc,
    )
    assert np.allclose(dr_q, 0.03, atol=1e-6)
    assert np.allclose(dz_q, -0.02, atol=1e-6)
    dr_sub, dz_sub = bm.field_eval(
        np.array([0.5]),
        np.array([0.2]),
        H=H,
        TH=TH,
        DR=DR,
        DZ=DZ,
        SIG_H=0.08,
        SIG_A=0.05,
        arc=arc,
        idx=np.arange(0, 25, 2),
    )
    assert dr_sub[0] == pytest.approx(0.03)
    assert dz_sub[0] == pytest.approx(-0.02)

    # shipped_residuals: identical source/target -> ~0 forward & backward residuals
    pts = np.array(
        [
            [0.0, 0.0, 0.0],
            [0.2, 0.0, 0.0],
            [0.0, 0.2, 0.0],
            [0.2, 0.2, 0.0],
        ]
    )
    tris = np.array([[0, 1, 2], [1, 3, 2]])
    surf = bm.ParamSurface(pts, tris)
    mh_w = np.ones(len(pts))
    act_idx = np.arange(len(pts))
    res = bm.shipped_residuals(
        np.zeros_like(pts),
        mh_pos=pts,
        mh_ctr=np.zeros(2),
        mh_axis=np.zeros((2, 2)),
        mh_crotch=0.0,
        L_mh=1.0,
        act_idx=act_idx,
        mh_w=mh_w,
        src_surf=surf,
        mh_tris=tris,
        src_verts=act_idx,
        sk_w_all=mh_w,
        skP_fat=pts,
        param_coords=lambda p, *_: (p, None),
        pct_cm=lambda d: {"p50": float(np.median(d) * 100.0), "max": float(np.max(d) * 100.0)},
    )
    assert res["forward_hm08_to_source"]["max"] == pytest.approx(0.0, abs=1e-12)
    assert res["backward_source_to_hm08_matched"]["max"] == pytest.approx(0.0, abs=1e-12)
    assert res["backward_coverage"] == pytest.approx(1.0)
    assert res["backward_n"] == len(pts)

    # Verify shipped_residuals works cleanly without scipy installed.
    no_scipy_probe = (
        "import sys, numpy as np\n"
        f"sys.path.insert(0, {str(V2)!r})\n"
        "sys.modules['scipy'] = None\n"
        "sys.modules['scipy.spatial'] = None\n"
        "import body_machinery as bm\n"
        "pts = np.array([[0.,0.,0.],[0.2,0.,0.],[0.,0.2,0.],[0.2,0.2,0.]])\n"
        "tris = np.array([[0,1,2],[1,3,2]])\n"
        "surf = bm.ParamSurface(pts, tris)\n"
        "w = np.ones(4); idx = np.arange(4)\n"
        "res = bm.shipped_residuals(np.zeros_like(pts), mh_pos=pts, mh_ctr=np.zeros(2), "
        "mh_axis=np.zeros((2,2)), mh_crotch=0.0, L_mh=1.0, act_idx=idx, mh_w=w, "
        "src_surf=surf, mh_tris=tris, src_verts=idx, sk_w_all=w, skP_fat=pts, "
        "param_coords=lambda p, *_: (p, None), pct_cm=lambda d: float(np.max(d)))\n"
        "assert res['backward_n'] == 4 and res['forward_hm08_to_source'] < 1e-12\n"
    )
    subprocess.run([sys.executable, "-c", no_scipy_probe], check=True)


def test_v2_common_geom_import_and_helpers():
    """``v2_common.geom`` imports with zero ``bpy``, zero ``scipy``, zero file
    reads, and zero stdout/stderr, and its pure geometry helpers work cleanly."""
    probe = (
        "import builtins, sys\n"
        f"sys.path.insert(0, {str(V2)!r})\n"
        "sys.modules['bpy'] = None\n"
        "sys.modules['scipy'] = None\n"
        "real_open = builtins.open\n"
        "opened = []\n"
        "def guarded_open(file, *a, **kw):\n"
        "    s = str(file)\n"
        "    if not s.endswith(('.py', '.pyc')):\n"
        "        opened.append(s)\n"
        "    return real_open(file, *a, **kw)\n"
        "builtins.open = guarded_open\n"
        "import v2_common\n"
        "from v2_common import geom\n"
        "assert opened == [], f'unexpected file reads on import: {opened}'\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout == ""
    assert proc.stderr == ""

    from v2_common import geom

    # loop_roughness
    assert geom.loop_roughness(np.zeros((7, 3))) is None
    ang = np.linspace(0.0, 2.0 * np.pi, 64, endpoint=False)
    circle = np.stack([np.cos(ang), np.sin(ang), np.zeros_like(ang)], axis=1)
    noisy = circle.copy()
    noisy[::2, :2] *= 1.15
    assert geom.loop_roughness(circle) < 0.02
    assert geom.loop_roughness(noisy) > geom.loop_roughness(circle) * 3.0

    # world_co
    class _FakeVerts:
        def __init__(self, coords):
            self._coords = np.asarray(coords, dtype=np.float64)

        def __len__(self):
            return len(self._coords)

        def foreach_get(self, attr, out):
            assert attr == "co"
            out[:] = self._coords.ravel()

    class _FakeEdge:
        def __init__(self, a, b):
            self.vertices = (a, b)

    class _FakeMesh:
        def __init__(self, coords, edges):
            self.vertices = _FakeVerts(coords)
            self.edges = [_FakeEdge(a, b) for a, b in edges]

    class _FakeObj:
        def __init__(self, coords, edges, mat):
            self.data = _FakeMesh(coords, edges)
            self.matrix_world = mat

    M = np.array(
        [
            [0.0, -1.0, 0.0, 1.0],
            [1.0, 0.0, 0.0, 2.0],
            [0.0, 0.0, 1.0, 3.0],
            [0.0, 0.0, 0.0, 1.0],
        ]
    )
    obj = _FakeObj([[1.0, 0.0, 0.0], [0.0, 2.0, 0.0]], [(0, 1)], M)
    wco, M_out = geom.world_co(obj)
    assert np.allclose(M_out, M)
    assert np.allclose(wco, [[1.0, 3.0, 3.0], [-1.0, 2.0, 3.0]])

    # islands
    iso_obj = _FakeObj(np.zeros((5, 3)), [(0, 1), (1, 2), (3, 4)], np.eye(4))
    comps = sorted(sorted(c) for c in geom.islands(iso_obj))
    assert comps == [[0, 1, 2], [3, 4]]

    # tri_tri
    p1, p2, p3 = np.array([0.0, 0.0, 0.0]), np.array([2.0, 0.0, 0.0]), np.array([0.0, 2.0, 0.0])
    q1, q2, q3 = np.array([0.5, 0.5, -1.0]), np.array([0.5, 0.5, 1.0]), np.array([1.5, 0.5, 0.0])
    assert geom.tri_tri(p1, p2, p3, q1, q2, q3) is True
    assert geom.tri_tri(p1, p2, p3, p1 + [0, 0, 1], p2 + [0, 0, 1], p3 + [0, 0, 1]) is False


def test_v2_common_blender_scene_helpers(monkeypatch, capsys):
    """Mocked unit tests for ``aim_camera``, ``point_camera``, ``add_camera``,
    ``bbox_of``, ``render_view``, ``set_world``, and ``append_from``."""
    import contextlib
    import math
    from types import SimpleNamespace
    from v2_common import blender_scene

    class _FakeQuat:
        def __init__(self, track, up, vec):
            self.track = track
            self.up = up
            self.vec = vec

        def to_euler(self):
            return (self.track, self.up, tuple(self.vec))

    class _FakeVec:
        def __init__(self, vals):
            self._v = tuple(float(x) for x in vals)

        def __iter__(self):
            return iter(self._v)

        def __sub__(self, other):
            return _FakeVec(a - b for a, b in zip(self._v, other._v))

        def to_track_quat(self, track, up):
            return _FakeQuat(track, up, self._v)

    class _FakeMat:
        def __init__(self, offset):
            self._off = offset

        def __matmul__(self, vec):
            return _FakeVec(a + b for a, b in zip(vec, self._off))

    linked_objects = []
    render_calls = []

    class _FakeCollectionObjects:
        def link(self, obj):
            linked_objects.append(obj)

    class _FakeLibraries:
        def __init__(self, available):
            self._available = available

        @contextlib.contextmanager
        def load(self, path, link=False):
            assert link is False
            src = SimpleNamespace(objects=list(self._available.keys()))
            dst = SimpleNamespace(objects=[])
            yield src, dst
            dst.objects = [self._available[n] for n in dst.objects]

    available_lib_objs = {"TissueHead": SimpleNamespace(name="TissueHead"), "Ear_L": SimpleNamespace(name="Ear_L")}
    fake_bpy = SimpleNamespace(
        data=SimpleNamespace(
            cameras=SimpleNamespace(new=lambda name: SimpleNamespace(name=name, lens=50)),
            objects=SimpleNamespace(
                new=lambda name, data: SimpleNamespace(name=name, data=data, location=None, rotation_euler=None)
            ),
            libraries=_FakeLibraries(available_lib_objs),
        ),
        context=SimpleNamespace(collection=SimpleNamespace(objects=_FakeCollectionObjects())),
        ops=SimpleNamespace(
            render=SimpleNamespace(render=lambda write_still=True: render_calls.append(write_still))
        ),
    )

    monkeypatch.setattr(blender_scene, "bpy", fake_bpy)
    monkeypatch.setattr(blender_scene, "Vector", _FakeVec)

    # aim_camera without loc and with loc
    obj = SimpleNamespace(location=(1.0, 2.0, 3.0), rotation_euler=None)
    blender_scene.aim_camera(obj, (4.0, 6.0, 3.0))
    assert obj.rotation_euler == ("-Z", "Y", (3.0, 4.0, 0.0))

    blender_scene.aim_camera(obj, (0.0, 0.0, 1.0), loc=(0.0, -2.0, 1.0))
    assert obj.location == (0.0, -2.0, 1.0)
    assert obj.rotation_euler == ("-Z", "Y", (0.0, 2.0, 0.0))

    # point_camera default target and explicit target
    cam = SimpleNamespace(location=None, rotation_euler=None)
    blender_scene.point_camera(cam, (-2.1, -0.35, 1.02))
    d = np.array((0, 0, 0.95), dtype=float) - np.array((-2.1, -0.35, 1.02), dtype=float)
    assert cam.location == (-2.1, -0.35, 1.02)
    assert cam.rotation_euler == pytest.approx(
        (
            math.atan2(d[2], math.hypot(d[0], d[1])) + math.pi / 2,
            0,
            math.atan2(d[1], d[0]) - math.pi / 2,
        )
    )

    # add_camera with default aim=aim_camera and explicit custom aim callback
    co = blender_scene.add_camera("CamDefault", (0.0, -2.0, 1.0), (0.0, 0.0, 1.0), lens=42)
    assert co.location == (0.0, -2.0, 1.0)
    assert co.data.lens == 42
    assert co.rotation_euler == ("-Z", "Y", (0.0, 2.0, 0.0))
    assert co in linked_objects

    custom_calls = []
    co2 = blender_scene.add_camera(
        "CamCustom", (1.0, 0.0, 0.0), (0.0, 0.0, 0.0), aim=lambda c, t: custom_calls.append((c.name, t))
    )
    assert custom_calls == [("CamCustom", (0.0, 0.0, 0.0))]
    assert co2.data.lens == 55

    # bbox_of skips non-MESH objects and transforms corners by matrix_world
    mesh_obj = SimpleNamespace(
        type="MESH",
        bound_box=[(0, 0, 0), (1, 2, 3)],
        matrix_world=_FakeMat((10, 20, 30)),
    )
    light_obj = SimpleNamespace(
        type="LIGHT",
        bound_box=[(-999, -999, -999)],
        matrix_world=_FakeMat((0, 0, 0)),
    )
    mn, mx = blender_scene.bbox_of([light_obj, mesh_obj])
    assert tuple(mn) == (10.0, 20.0, 30.0)
    assert tuple(mx) == (11.0, 22.0, 33.0)

    # render_view sets camera/filepath, invokes render, and prints path
    scene = SimpleNamespace(camera=None, render=SimpleNamespace(filepath=None))
    blender_scene.render_view(scene, co, "/tmp/out_a.png")
    blender_scene.render_view(scene, co2, "/tmp/out_b.png", flush=False)
    assert scene.camera is co2
    assert scene.render.filepath == "/tmp/out_b.png"
    assert render_calls == [True, True]
    out_lines = capsys.readouterr().out.splitlines()
    assert out_lines == ["RENDERED /tmp/out_a.png", "RENDERED /tmp/out_b.png"]

    # set_world writes inverse-transformed local vertex coords and calls update()
    written = {}
    updated = []

    class _Verts:
        def foreach_set(self, attr, vals):
            written[attr] = np.array(vals, dtype=np.float64)

    mesh_target = SimpleNamespace(
        data=SimpleNamespace(vertices=_Verts(), update=lambda: updated.append(True))
    )
    M = np.array(
        [
            [0.0, -1.0, 0.0, 1.0],
            [1.0, 0.0, 0.0, 2.0],
            [0.0, 0.0, 1.0, 3.0],
            [0.0, 0.0, 0.0, 1.0],
        ]
    )
    world_pts = np.array([[1.0, 3.0, 3.0], [-1.0, 2.0, 3.0]])
    blender_scene.set_world(mesh_target, world_pts, M)
    assert np.allclose(written["co"].reshape(-1, 3), [[1.0, 0.0, 0.0], [0.0, 2.0, 0.0]])
    assert updated == [True]

    # append_from filters by present names and links into collection
    got = blender_scene.append_from("/tmp/lib.blend", ["TissueHead", "Missing", "Ear_L"])
    assert [o.name for o in got] == ["TissueHead", "Ear_L"]
    assert available_lib_objs["TissueHead"] in linked_objects
    assert available_lib_objs["Ear_L"] in linked_objects


def _synthetic_grid_mesh(nx: int = 3, ny: int = 3, spacing: float = 0.1):
    """Build a small planar triangulated grid plus adjacency / dense Laplacian."""
    xs = np.arange(nx, dtype=np.float64) * spacing
    ys = np.arange(ny, dtype=np.float64) * spacing
    verts = np.array([[x, y, 0.0] for y in ys for x in xs], dtype=np.float64)
    tris = []
    for j in range(ny - 1):
        for i in range(nx - 1):
            v00 = j * nx + i
            v10 = v00 + 1
            v01 = v00 + nx
            v11 = v01 + 1
            tris.append([v00, v10, v01])
            tris.append([v10, v11, v01])
    faces = np.array(tris, dtype=np.int64)
    edges = bm.body_edges(faces)
    n = len(verts)
    adj = np.zeros((n, n), dtype=np.float64)
    adj[edges[:, 0], edges[:, 1]] = 1.0
    adj[edges[:, 1], edges[:, 0]] = 1.0
    deg = np.maximum(adj.sum(axis=1), 1.0)
    lap_op = adj / deg[:, None]
    nbrs = [np.flatnonzero(adj[v]) for v in range(n)]
    return verts, faces, edges, nbrs, lap_op


def test_repair_quantised_unit_and_equivalence():
    pos_a, faces, edges, _, _ = _synthetic_grid_mesh()
    pos_b = pos_a.copy()
    pos_b[:, 0] *= 1.05
    # Push centre vertex (4) past neighbours to flip incident triangles.
    delta = np.zeros_like(pos_a)
    delta[4] = np.array([0.14, 0.14, 0.0])
    q0 = bm.quantise(delta)

    # Reference implementation matching replaced build_hyper_proof.py:fold_repair_q
    q_ref = q0.copy()
    rounds_ref = 600
    ok_ref = False
    for rnd in range(1, 601):
        cur = bm.dequantise(q_ref)
        d_raw = bm.face_dots(pos_a, faces, cur)
        d_mac = bm.face_dots(pos_b, faces, cur)
        if d_raw.min() >= 0.01 and d_mac.min() >= 0.01:
            rounds_ref, ok_ref = rnd - 1, True
            break
        weak = np.where((d_raw < 0.02) | (d_mac < 0.02))[0]
        badv = np.unique(faces[weak].ravel())
        nbr = np.unique(
            edges[np.isin(edges[:, 0], badv) | np.isin(edges[:, 1], badv)].ravel()
        )
        att = np.ones(len(pos_a))
        att[badv] *= 0.90
        att[np.setdiff1d(nbr, badv)] *= 0.97
        q_ref = np.round(q_ref * att[:, None], 3)

    q_out, rounds_out, ok_out = bm.repair_quantised(
        q0, (pos_a, pos_b), faces, edges, margin_floor=0.01, margin_band=0.02
    )
    assert ok_out is True and ok_out == ok_ref
    assert rounds_out == rounds_ref and rounds_out > 0
    assert np.array_equal(q_out, q_ref)
    cur_out = bm.dequantise(q_out)
    assert bm.face_dots(pos_a, faces, cur_out).min() >= 0.01
    assert bm.face_dots(pos_b, faces, cur_out).min() >= 0.01

    # Non-convergence when max_rounds is too tight.
    _, rounds_nc, ok_nc = bm.repair_quantised(
        q0, (pos_a, pos_b), faces, edges, max_rounds=1
    )
    assert ok_nc is False and rounds_nc == 1


def test_graph_smooth_and_repair_attenuated_unit_and_equivalence():
    pos_a, faces, _, nbrs, lap_op = _synthetic_grid_mesh()
    pos_b = pos_a.copy()
    pos_b[:, 1] *= 1.04

    # graph_smooth: 2D and 1D equivalence against replaced helper
    vec = np.zeros_like(pos_a)
    vec[4] = np.array([0.2, -0.1, 0.05])
    mask = np.zeros(len(pos_a), dtype=bool)
    mask[[1, 3, 4, 5, 7]] = True

    ref_2d = vec.copy()
    for _ in range(3):
        sm = lap_op @ ref_2d
        ref_2d = np.where(mask[:, None], 0.65 * ref_2d + 0.35 * sm, ref_2d)
    out_2d = bm.graph_smooth(vec, lap_op, mask, passes=3, blend=0.35)
    assert np.allclose(out_2d, ref_2d, atol=0.0, rtol=0.0)
    assert np.array_equal(out_2d[~mask], vec[~mask])

    scalar = np.ones(len(pos_a))
    scalar[4] = 0.5
    out_1d = bm.graph_smooth(scalar, lap_op, mask, passes=2, blend=0.5)
    ref_1d = scalar.copy()
    for _ in range(2):
        ref_1d = np.where(mask, 0.5 * ref_1d + 0.5 * (lap_op @ ref_1d), ref_1d)
    assert np.allclose(out_1d, ref_1d, atol=0.0, rtol=0.0)

    # repair_attenuated: exact equivalence with v2 (2 passes, 0.5 blend) and v3 (1 pass, 0.35 blend),
    # including overlap semantics where vertices in both bad_verts and ring receive both 0.82 and 0.94.
    base_delta = np.zeros_like(pos_a)
    inc_raw = np.zeros_like(pos_a)
    inc_raw[4] = np.array([0.14, 0.14, 0.0])

    for passes, blend, max_r in ((2, 0.5, 80), (1, 0.35, 60)):
        att_ref = np.ones(len(pos_a))
        av_ref = inc_raw.copy()
        ok_ref, rnd_ref = False, max_r
        for rnd in range(max_r):
            D = base_delta + av_ref
            d0 = bm.face_dots(pos_a, faces, D)
            d1 = bm.face_dots(pos_b, faces, D)
            if not np.any(d0 < 0.0) and not np.any(d1 < 0.0):
                ok_ref, rnd_ref = True, rnd
                break
            bad = (d0 < 0.01) | (d1 < 0.01)
            bv = np.unique(faces[bad])
            ring = np.unique(np.concatenate([nbrs[v] for v in bv]))
            att_ref[bv] *= 0.82
            att_ref[ring] *= 0.94
            for _ in range(passes):
                att_ref = np.where(
                    mask, (1.0 - blend) * att_ref + blend * (lap_op @ att_ref), att_ref
                )
            att_ref = np.clip(att_ref, 0.10, 1.0)
            av_ref = att_ref[:, None] * inc_raw

        av_out, att_out, ok_out, rnd_out = bm.repair_attenuated(
            base_delta,
            inc_raw,
            (pos_a, pos_b),
            faces,
            nbrs,
            lap_op,
            mask,
            max_rounds=max_r,
            smooth_passes=passes,
            smooth_blend=blend,
        )
        assert ok_out is True and ok_out == ok_ref
        assert rnd_out == rnd_ref and rnd_out > 0
        assert np.allclose(att_out, att_ref, atol=1e-14)
        assert np.allclose(av_out, av_ref, atol=1e-14)
        # Verify overlap semantics: centre vertex 4 was in both bad_verts and ring.
        assert att_out[4] < 0.82 * 0.94 + 1e-6

    # face_support_mask (v52 pattern): inherited low-dot face outside support is ignored.
    base_low = np.zeros_like(pos_a)
    # Tilt corner vertex 0 so face [0, 1, 3] sits near dot ~0.005 (> 0, < 0.01) permanently.
    base_low[0] = np.array([0.049, 0.049, 0.0])
    supp = np.zeros(len(pos_a), dtype=bool)
    supp[[4, 5, 7, 8]] = True
    inc_v52 = np.zeros_like(pos_a)
    inc_v52[8] = np.array([-0.14, -0.14, 0.0])  # flips face incident to vertex 8
    _, att_masked, ok_masked, _ = bm.repair_attenuated(
        base_low,
        inc_v52,
        (pos_a, pos_b),
        faces,
        nbrs,
        lap_op,
        supp,
        max_rounds=60,
        smooth_passes=1,
        smooth_blend=0.35,
        face_support_mask=supp,
    )
    assert ok_masked is True
    # Vertex 0 is outside supp and its low-dot face was filtered out, so att[0] stays 1.0.
    assert att_masked[0] == pytest.approx(1.0)


def test_bad_faces_and_relax_folds_unit_and_equivalence():
    pos_a, faces, _, nbrs, lap_op = _synthetic_grid_mesh()
    pos_b = pos_a.copy()
    pos_b[:, 0] *= 1.05

    delta = np.zeros_like(pos_a)
    delta[4] = np.array([0.13, 0.13, 0.0])
    weight = np.zeros(len(pos_a), dtype=np.float64)
    weight[[1, 3, 4, 5, 7]] = 0.8

    bad, mind = bm.bad_faces(delta, (pos_a, pos_b), faces, thresh=0.03)
    assert bad.any() and mind < 0.0

    # Reference implementation matching build_target.py / build_masculine.py
    ref = delta.copy()
    rnd_ref, ok_ref = 60, False
    for rnd in range(60):
        b_mask, m_dot = bm.bad_faces(ref, (pos_a, pos_b), faces, thresh=0.03)
        if not b_mask.any():
            rnd_ref, ok_ref = rnd, True
            break
        bv = np.unique(faces[b_mask])
        grow = np.unique(np.concatenate([nbrs[v] for v in bv]))
        grow = grow[weight[grow] > 0.003]
        sm = lap_op @ ref
        ref[grow] = ref[grow] + 0.5 * weight[grow][:, None] * (sm[grow] - ref[grow])

    out, rnd_out, mind_out, ok_out = bm.relax_folds(
        delta, (pos_a, pos_b), faces, nbrs, lap_op, weight, thresh=0.03, max_rounds=60
    )
    assert ok_out is True and ok_out == ok_ref
    assert rnd_out == rnd_ref and rnd_out > 0
    assert mind_out >= 0.03
    assert np.allclose(out, ref, atol=1e-14)
    # Vertices with weight <= weight_floor are untouched.
    assert np.array_equal(out[weight <= 0.003], delta[weight <= 0.003])

    # Non-convergence when max_rounds is too tight.
    _, rnd_nc, _, ok_nc = bm.relax_folds(
        delta, (pos_a, pos_b), faces, nbrs, lap_op, weight, max_rounds=1
    )
    assert ok_nc is False and rnd_nc == 1


def test_core_geometry_repair_inc_extended_kwargs_and_equivalence():
    from core.errors import GeometryError
    from core.geometry import repair_inc as app_repair_inc

    pos, faces, edges, _, _ = _synthetic_grid_mesh()
    base_delta = np.zeros_like(pos)
    inc_flip = np.zeros_like(pos)
    inc_flip[4] = np.array([0.14, 0.14, 0.0])

    # Reference implementation matching replaced build_instance_packs.py:_repair_increment
    nb = face_normals(pos, faces)
    inc_ref = inc_flip.copy()
    for _ in range(600):
        nn = face_normals(pos + base_delta + inc_ref, faces)
        dots = np.einsum("ij,ij->i", nb, nn)
        weak = np.where(dots < 0.01)[0]
        if len(weak) == 0:
            break
        badv = np.unique(faces[weak].ravel())
        if np.abs(inc_ref[badv]).max() < 1e-12:
            break
        nbr = np.unique(
            edges[np.isin(edges[:, 0], badv) | np.isin(edges[:, 1], badv)].ravel()
        )
        att = np.ones(len(pos), dtype=np.float64)
        att[badv] *= 0.90
        att[np.setdiff1d(nbr, badv)] *= 0.97
        inc_ref = inc_ref * att[:, None]

    inc_out = app_repair_inc(
        pos,
        base_delta,
        inc_flip,
        faces,
        min_dot=0.01,
        max_iters=600,
        att_bad=0.90,
        att_nbr=0.97,
        apply_slope_limit=False,
        check_margin_on_entry=True,
        max_repair_fraction=1.0,
        min_step_tol=1e-12,
        raise_on_nonconvergence=True,
    )
    assert np.allclose(inc_out, inc_ref, atol=1e-14)
    assert count_flips(pos, pos + inc_out, faces) == 0

    # check_margin_on_entry: face with 0 < dot < min_dot is untouched by default,
    # but repaired when check_margin_on_entry=True.
    inc_graze = np.zeros_like(pos)
    # Tilt vertex 4 so triangle [4, 5, 7] is nearly perpendicular (~89.7 deg, dot ~0.005).
    inc_graze[4] = np.array([0.0, 0.0, 0.0])
    # Move vertex 4 close to edge (5, 7) in-plane? In-plane keeps normal +Z; tilt in Z instead.
    # Triangle [1, 4, 3]: rest normal +Z. Moving v4 to (0.05, 0.05, 0.0) keeps normal +Z;
    # rotating v4 around edge (1, 3) by ~89.6 deg yields dot ~0.007 > 0 and < 0.01.
    inc_graze[4] = np.array([-0.0497, -0.0497, 0.0707])
    dots_graze = np.einsum("ij,ij->i", nb, face_normals(pos + inc_graze, faces))
    assert dots_graze.min() > 0.0 and dots_graze.min() < 0.01

    default_out = app_repair_inc(pos, None, inc_graze, faces, min_dot=0.01)
    assert np.array_equal(default_out, inc_graze)

    margin_out = app_repair_inc(
        pos,
        None,
        inc_graze,
        faces,
        min_dot=0.01,
        att_bad=0.90,
        att_nbr=0.97,
        apply_slope_limit=False,
        check_margin_on_entry=True,
        max_repair_fraction=1.0,
    )
    dots_repaired = np.einsum("ij,ij->i", nb, face_normals(pos + margin_out, faces))
    assert dots_repaired.min() >= 0.01

    # raise_on_nonconvergence raises GeometryError when max_iters is exhausted.
    with pytest.raises(GeometryError, match="did not converge"):
        app_repair_inc(
            pos,
            base_delta,
            inc_flip,
            faces,
            min_dot=0.01,
            max_iters=1,
            att_bad=0.90,
            att_nbr=0.97,
            apply_slope_limit=False,
            check_margin_on_entry=True,
            max_repair_fraction=1.0,
            raise_on_nonconvergence=True,
        )

    # min_step_tol stops cleanly without raising when increment on bad_verts is below tol.
    tiny_inc = np.zeros_like(pos)
    tiny_inc[0] = np.array([1e-14, 0.0, 0.0])
    # Already-flipped base_delta so bad_f_mask is non-empty, but tiny_inc on bad_verts < 1e-12.
    res_tol = app_repair_inc(
        pos,
        inc_flip,
        tiny_inc,
        faces,
        min_dot=0.01,
        max_iters=5,
        att_bad=0.90,
        att_nbr=0.97,
        apply_slope_limit=False,
        check_margin_on_entry=True,
        max_repair_fraction=1.0,
        min_step_tol=1e-12,
        raise_on_nonconvergence=True,
    )
    assert np.array_equal(res_tol, tiny_inc)



