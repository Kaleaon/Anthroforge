#!/usr/bin/env python3
"""Generate deterministic float64 instance packs on ``base-head-v5`` for all
37 canonical ``head.*`` sliders (species-head-spec.md §3.1, §5.4 + brow-study.md).

Each slider field is authored in float64 over ``neutral_base_head_v5.groups.json``
vertex groups by anatomical layer:
- ``bone``: deforms ``Skull``, ``Muscles`` (underlying bone transport),
  ``SkullMandible``, and/or ``Ear_L``/``Ear_R``; runtime forward layer
  composition propagates ``Skull``/``Muscles`` -> ``TissueHead`` and
  ``SkullMandible`` -> ``Jaw``.
- ``muscle``: deforms ``Muscles`` and mimetic supraorbital zones without
  modifying ``Skull`` or ``SkullMandible``.
- ``tissue``: deforms ``TissueHead`` and/or ``Jaw`` soft tissue without
  modifying ``Skull``, ``Muscles``, or ``SkullMandible``.

Also updates ``library/sliders/head.*.json`` to register ``instances["base-head-v5"]``
while preserving ``build (own derivation from published craniometry)`` provenance.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

APP = Path(__file__).resolve().parent.parent
WS = APP.parent
sys.path.insert(0, str(APP))

from core.bases import BasePackage, BaseRegistry  # noqa: E402
from core.geometry import compute_vertex_normals, count_flips, smoothstep  # noqa: E402

SLIDERS_DIR = APP / "library" / "sliders"
INSTANCES_DIR = APP / "library" / "instances"
BASES_DIR = APP / "library" / "bases"


def lap_smooth_field(arr: np.ndarray, edges: np.ndarray, iters: int = 4) -> np.ndarray:
    out = np.asarray(arr, dtype=np.float64).copy()
    if len(edges) == 0 or iters <= 0:
        return out
    cnt = np.ones(len(out), dtype=np.float64)
    np.add.at(cnt, edges[:, 0], 1.0)
    np.add.at(cnt, edges[:, 1], 1.0)
    div = cnt[:, None] if out.ndim == 2 else cnt
    for _ in range(iters):
        acc = out.copy()
        np.add.at(acc, edges[:, 0], out[edges[:, 1]])
        np.add.at(acc, edges[:, 1], out[edges[:, 0]])
        out = acc / div
    return out


def group_weight(
    pos: np.ndarray,
    idx: np.ndarray,
    edges: np.ndarray,
    sigma: float = 0.048,
    smooth_iters: int = 4,
) -> np.ndarray:
    """Smooth spatial C-infinity mask from a vertex group's indicator so dense
    1-2 mm feature loops (lip return cage, socket return wall) move coherently
    with bounded spatial Jacobian instead of shearing across 1 mm edges."""
    n_verts = len(pos)
    raw = np.zeros(n_verts, dtype=np.float64)
    if len(idx) == 0:
        return raw
    raw[idx] = 1.0
    d2 = np.sum((pos[:, None, :] - pos[None, :, :]) ** 2, axis=2)
    K = np.exp(-0.5 * d2 / (sigma * sigma))
    w = (K @ raw) / np.maximum(K.sum(axis=1), 1e-12)
    return lap_smooth_field(w, edges, iters=smooth_iters)


def spatial_smooth_field(pos: np.ndarray, field: np.ndarray, sigma: float = 0.032) -> np.ndarray:
    """Nadaraya-Watson spatial smoothing ensuring Lipschitz gradient bound."""
    d2 = np.sum((pos[:, None, :] - pos[None, :, :]) ** 2, axis=2)
    K = np.exp(-0.5 * d2 / (sigma * sigma))
    return (K @ field) / np.maximum(K.sum(axis=1, keepdims=True), 1e-12)


def symmetrize_x(pos: np.ndarray, delta: np.ndarray) -> np.ndarray:
    """Enforce exact bilateral X symmetry across vertex pairs (x, y, z) <-> (-x, y, z)."""
    out = delta.copy()
    mirrored = pos.copy()
    mirrored[:, 0] *= -1.0
    # Vectorised nearest mirror lookup (4099 verts -> ~16M float ops, <50 ms at build time)
    d2 = np.sum((pos[:, None, :] - mirrored[None, :, :]) ** 2, axis=2)
    partner = np.argmin(d2, axis=1)
    min_d = np.sqrt(d2[np.arange(len(pos)), partner])
    valid = min_d < 1e-3
    if np.any(valid):
        avg = out.copy()
        avg[valid, 0] = 0.5 * (out[valid, 0] - out[partner[valid], 0])
        avg[valid, 1] = 0.5 * (out[valid, 1] + out[partner[valid], 1])
        avg[valid, 2] = 0.5 * (out[valid, 2] + out[partner[valid], 2])
        out = avg
    midline = np.abs(pos[:, 0]) < 1e-5
    out[midline, 0] = 0.0
    return out


def symmetrize_ear_pair(
    pos_l: np.ndarray,
    pos_r: np.ndarray,
    delta_l: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Mirror Ear_L delta cleanly onto Ear_R across X=0."""
    mir_l = pos_l.copy()
    mir_l[:, 0] *= -1.0
    d2 = np.sum((pos_r[:, None, :] - mir_l[None, :, :]) ** 2, axis=2)
    idx = np.argmin(d2, axis=1)
    delta_r = delta_l[idx].copy()
    delta_r[:, 0] *= -1.0
    return delta_l.astype(np.float64), delta_r.astype(np.float64)


def rodriguez_rot(axis: np.ndarray, angle_rad: float) -> np.ndarray:
    ax = np.asarray(axis, dtype=np.float64)
    ax = ax / np.linalg.norm(ax)
    kx, ky, kz = ax
    K = np.array([
        [0.0, -kz, ky],
        [kz, 0.0, -kx],
        [-ky, kx, 0.0],
    ], dtype=np.float64)
    c, s = float(np.cos(angle_rad)), float(np.sin(angle_rad))
    return np.eye(3) + s * K + (1.0 - c) * (K @ K)


def build_all_37_fields(head: BasePackage) -> dict[str, tuple[str, float, dict[str, np.ndarray]]]:
    """Return slider_id -> (layer, unit_scale, {mesh_name: full_scale_delta})."""
    th = head.meshes["TissueHead"]
    jaw = head.meshes["Jaw"]
    ear_l = head.meshes["Ear_L"]
    ear_r = head.meshes["Ear_R"]

    tpos, ttris, tedges = th.positions, th.triangles, th.edges
    jpos, jtris, jedges = jaw.positions, jaw.triangles, jaw.edges
    el_pos, el_edges = ear_l.positions, ear_l.edges
    er_pos = ear_r.positions

    tnor = compute_vertex_normals(
        tpos, ttris, zero_fallback=(0.0, 0.0, 0.0), dtype=np.float64, unit_face_normals=True
    )
    jnor = compute_vertex_normals(
        jpos, jtris, zero_fallback=(0.0, 0.0, 0.0), dtype=np.float64, unit_face_normals=True
    )

    sk_vid = head.layer_maps["skull_to_tissue_vid"]
    mu_vid = head.layer_maps["muscles_to_tissue_vid"]
    hinge = head.layer_maps["jaw_hinge"]  # (0, -0.2167, -0.1249)

    gt = head.vertex_groups["TissueHead"]
    gj = head.vertex_groups["Jaw"]
    gel = head.vertex_groups["Ear_L"]

    # Smooth spatial group masks on TissueHead & Jaw
    w_muzzle = group_weight(tpos, gt["Muzzle"], tedges, 0.050, 4)
    w_mtip = group_weight(tpos, gt["MuzzleTip"], tedges, 0.045, 4)
    w_nose = group_weight(tpos, gt["NoseLeather"], tedges, 0.038, 4)
    w_bridge = group_weight(tpos, gt["MuzzleBridge"], tedges, 0.045, 4)
    w_cran = group_weight(tpos, gt["Cranium"], tedges, 0.055, 4)
    w_dome = group_weight(tpos, gt["CraniumDome"], tedges, 0.050, 4)
    w_cheek = group_weight(
        tpos,
        np.union1d(gt["CheekL"], gt["CheekR"]),
        tedges,
        0.048,
        4,
    )
    w_brow = group_weight(
        tpos,
        np.union1d(gt["BrowL"], gt["BrowR"]),
        tedges,
        0.045,
        4,
    )
    w_sock_l = group_weight(tpos, gt["EyeSocketL"], tedges, 0.045, 4)
    w_sock_r = group_weight(tpos, gt["EyeSocketR"], tedges, 0.045, 4)
    w_sock = np.clip(w_sock_l + w_sock_r, 0.0, 1.0)
    w_jaw_chin = group_weight(jpos, gj["Chin"], jedges, 0.048, 4)
    w_jaw_lip = group_weight(jpos, gj["LipCage"], jedges, 0.035, 3)

    # Neck collar protection mask so neck socket rim never tears
    neck_keep_t = smoothstep(-0.44, -0.26, tpos[:, 1], dtype=np.float64)
    neck_keep_j = smoothstep(-0.35, -0.18, jpos[:, 1], dtype=np.float64)

    def bone_from_surface(
        dt: np.ndarray | None = None,
        dj: np.ndarray | None = None,
        sigma: float = 0.034,
    ) -> dict[str, np.ndarray]:
        """Map smooth cranial/mandibular fields onto Skull, Muscles, and SkullMandible."""
        res: dict[str, np.ndarray] = {}
        if dt is not None:
            dt_sym = spatial_smooth_field(tpos, symmetrize_x(tpos, dt), sigma=sigma)
            dt_sym = lap_smooth_field(dt_sym, tedges, 3)
            res["Skull"] = dt_sym[sk_vid].astype(np.float64)
            res["Muscles"] = dt_sym[mu_vid].astype(np.float64)
        if dj is not None:
            dj_sym = spatial_smooth_field(jpos, symmetrize_x(jpos, dj), sigma=sigma)
            dj_sym = lap_smooth_field(dj_sym, jedges, 3)
            res["SkullMandible"] = dj_sym.astype(np.float64)
        return res

    eye_l_c = head.meshes["Eyeball_L"].positions.mean(axis=0)
    eye_r_c = head.meshes["Eyeball_R"].positions.mean(axis=0)
    nose_c = tpos[gt["NoseLeather"]].mean(axis=0)

    out: dict[str, tuple[str, float, dict[str, np.ndarray]]] = {}

    # ------------------------------------------------------------------
    # 1-4. Muzzle (bone layer, unified rostrum + anterior mandible)
    # ------------------------------------------------------------------
    # 1. head.muzzle.length: exact C1 rostrum extension along +Y
    # Fixed behind anterior orbit (y <= 0.14), smooth stretch over bridge (0.14..0.30),
    # and exact rigid translation over anterior muzzle tip & NoseLeather (y >= 0.30).
    dt = np.zeros_like(tpos)
    dj = np.zeros_like(jpos)
    dt[:, 1] = 0.088 * smoothstep(0.14, 0.30, tpos[:, 1], dtype=np.float64)
    dj[:, 1] = 0.088 * smoothstep(0.14, 0.30, jpos[:, 1], dtype=np.float64)
    out["head.muzzle.length"] = (
        "bone",
        100.0,
        {
            "Skull": dt[sk_vid].astype(np.float64),
            "Muscles": dt[mu_vid].astype(np.float64),
            "SkullMandible": dj.astype(np.float64),
        },
    )

    # 2. head.muzzle.width: rostrum lateral X expansion
    dt = np.zeros_like(tpos)
    dj = np.zeros_like(jpos)
    mw_t = smoothstep(0.08, 0.36, tpos[:, 1], dtype=np.float64) * w_muzzle
    mw_j = smoothstep(0.08, 0.36, jpos[:, 1], dtype=np.float64)
    dt[:, 0] = 0.24 * tpos[:, 0] * mw_t
    dj[:, 0] = 0.24 * jpos[:, 0] * mw_j
    out["head.muzzle.width"] = ("bone", 100.0, bone_from_surface(dt, dj))

    # 3. head.muzzle.taper: +100 = narrower pointed tip, -100 = broader blocky tip
    dt = np.zeros_like(tpos)
    dj = np.zeros_like(jpos)
    tip_grad_t = smoothstep(0.16, 0.48, tpos[:, 1], dtype=np.float64) * np.maximum(w_mtip, 0.7 * w_muzzle)
    tip_grad_j = smoothstep(0.16, 0.48, jpos[:, 1], dtype=np.float64)
    dt[:, 0] = -0.28 * tpos[:, 0] * tip_grad_t
    dt[:, 2] = -0.012 * tip_grad_t * smoothstep(-0.18, -0.02, tpos[:, 2], dtype=np.float64)
    dj[:, 0] = -0.28 * jpos[:, 0] * tip_grad_j
    out["head.muzzle.taper"] = ("bone", 100.0, bone_from_surface(dt, dj))

    # 4. head.muzzle.depth: vertical rostrum height (bridge up + oral rim/chin deeper)
    dt = np.zeros_like(tpos)
    dj = np.zeros_like(jpos)
    md_t = smoothstep(0.08, 0.38, tpos[:, 1], dtype=np.float64) * w_muzzle
    oral_z = -0.165
    dt[:, 2] = 0.20 * (tpos[:, 2] - oral_z) * md_t + 0.018 * w_bridge
    dj[:, 2] = 0.20 * (jpos[:, 2] - oral_z) * smoothstep(0.08, 0.38, jpos[:, 1], dtype=np.float64)
    out["head.muzzle.depth"] = ("bone", 100.0, bone_from_surface(dt, dj))

    # 5. head.nose.size: rhinarium / nose tip radial expansion (bone layer per record)
    dt = (tpos - nose_c) * (0.28 * w_nose[:, None])
    dt[:, 1] += 0.012 * w_nose
    out["head.nose.size"] = ("bone", 100.0, bone_from_surface(dt, None))

    # ------------------------------------------------------------------
    # 6-12. Cranium, Stop, & Forehead (bone layer)
    # ------------------------------------------------------------------
    # 6. head.cranium.width
    dt = np.zeros_like(tpos)
    cw_mask = w_cran * neck_keep_t * (1.0 - 0.6 * smoothstep(0.05, 0.20, tpos[:, 1], dtype=np.float64))
    dt[:, 0] = 0.22 * tpos[:, 0] * cw_mask
    out["head.cranium.width"] = ("bone", 100.0, bone_from_surface(dt, None))

    # 7. head.cranium.height
    dt = np.zeros_like(tpos)
    ch_mask = w_cran * smoothstep(-0.06, 0.14, tpos[:, 2], dtype=np.float64) * neck_keep_t
    dt[:, 2] = 0.055 * ch_mask
    out["head.cranium.height"] = ("bone", 100.0, bone_from_surface(dt, None))

    # 8. head.cranium.length: posterior cranial vault extension (-Y at occiput)
    dt = np.zeros_like(tpos)
    occ_mask = (
        w_cran
        * (1.0 - smoothstep(-0.30, 0.02, tpos[:, 1], dtype=np.float64))
        * smoothstep(-0.08, 0.12, tpos[:, 2], dtype=np.float64)
    )
    dt[:, 1] = -0.065 * occ_mask
    out["head.cranium.length"] = ("bone", 100.0, bone_from_surface(dt, None))

    # 9. head.cranium.rise: dorsal dome vaulting above orbits
    dt = np.zeros_like(tpos)
    dt[:, 2] = 0.058 * w_dome * neck_keep_t
    out["head.cranium.rise"] = ("bone", 100.0, bone_from_surface(dt, None))

    # 10. head.stop.angle: steeper step at nasofrontal junction (+Z forehead / -Z nasal root)
    dt = np.zeros_like(tpos)
    stop_band = (
        np.exp(-((tpos[:, 1] - 0.14) / 0.085) ** 2)
        * smoothstep(-0.02, 0.09, tpos[:, 2], dtype=np.float64)
        * (1.0 - smoothstep(0.08, 0.17, np.abs(tpos[:, 0]), dtype=np.float64))
    )
    fore_band = (
        np.exp(-((tpos[:, 1] - 0.03) / 0.09) ** 2)
        * smoothstep(0.03, 0.15, tpos[:, 2], dtype=np.float64)
        * (1.0 - smoothstep(0.09, 0.18, np.abs(tpos[:, 0]), dtype=np.float64))
    )
    dt[:, 2] = -0.026 * stop_band + 0.022 * fore_band
    dt[:, 1] = -0.016 * stop_band + 0.010 * fore_band
    out["head.stop.angle"] = ("bone", 100.0, bone_from_surface(dt, None))

    # 11. head.stop.depth: vertical depth pocket at stop
    dt = np.zeros_like(tpos)
    sdep = (
        np.exp(-((tpos[:, 1] - 0.15) / 0.075) ** 2)
        * smoothstep(-0.01, 0.08, tpos[:, 2], dtype=np.float64)
        * (1.0 - smoothstep(0.075, 0.15, np.abs(tpos[:, 0]), dtype=np.float64))
    )
    dt[:, 2] = -0.032 * sdep
    dt[:, 1] = -0.014 * sdep
    out["head.stop.depth"] = ("bone", 100.0, bone_from_surface(dt, None))

    # 12. head.forehead.width: frontal bone lateral flare
    dt = np.zeros_like(tpos)
    fw_mask = (
        np.maximum(w_brow, w_cran)
        * np.exp(-((tpos[:, 1] - 0.04) / 0.14) ** 2)
        * smoothstep(0.01, 0.12, tpos[:, 2], dtype=np.float64)
    )
    dt[:, 0] = 0.24 * tpos[:, 0] * fw_mask
    out["head.forehead.width"] = ("bone", 100.0, bone_from_surface(dt, None))

    # ------------------------------------------------------------------
    # 13-17. Jaw & Cheek (bone layer)
    # ------------------------------------------------------------------
    lip_keep_j = 1.0 - 0.85 * w_jaw_lip

    # 13. head.jaw.depth: lower mandibular border downward (-Z), oral seal preserved
    dj = np.zeros_like(jpos)
    jd_mask = (1.0 - smoothstep(-0.26, -0.16, jpos[:, 2], dtype=np.float64)) * neck_keep_j * lip_keep_j
    dj[:, 2] = -0.048 * jd_mask
    out["head.jaw.depth"] = ("bone", 100.0, bone_from_surface(None, dj))

    # 14. head.jaw.length: mandibular symphysis / chin forward reach (+Y)
    dj = np.zeros_like(jpos)
    jl_mask = w_jaw_chin * lip_keep_j
    dj[:, 1] = 0.045 * jl_mask
    out["head.jaw.length"] = ("bone", 100.0, bone_from_surface(None, dj))

    # 15. head.jaw.width: bigonial / posterior mandible lateral X width + masseter base
    dt = np.zeros_like(tpos)
    dj = np.zeros_like(jpos)
    jw_j = (1.0 - 0.65 * smoothstep(0.08, 0.35, jpos[:, 1], dtype=np.float64)) * neck_keep_j * lip_keep_j
    jw_t = (
        w_cheek
        * (1.0 - smoothstep(-0.08, 0.02, tpos[:, 2], dtype=np.float64))
        * (1.0 - smoothstep(0.04, 0.18, tpos[:, 1], dtype=np.float64))
    )
    dj[:, 0] = 0.22 * jpos[:, 0] * jw_j
    dt[:, 0] = 0.16 * tpos[:, 0] * jw_t
    out["head.jaw.width"] = ("bone", 100.0, bone_from_surface(dt, dj))

    # 16. head.jaw.depth_profile: symphysis vs gonial depth balance
    dj = np.zeros_like(jpos)
    lower_only = (1.0 - smoothstep(-0.25, -0.16, jpos[:, 2], dtype=np.float64)) * neck_keep_j * lip_keep_j
    ant_vs_post = 2.0 * smoothstep(-0.12, 0.28, jpos[:, 1], dtype=np.float64) - 1.0
    dj[:, 2] = -0.034 * lower_only * ant_vs_post
    out["head.jaw.depth_profile"] = ("bone", 100.0, bone_from_surface(None, dj))

    # 17. head.cheek.width: zygomatic arch lateral flare
    dt = np.zeros_like(tpos)
    zygo = (
        w_cheek
        * np.exp(-((tpos[:, 1] - (-0.01)) / 0.16) ** 2)
        * smoothstep(-0.16, -0.03, tpos[:, 2], dtype=np.float64)
    )
    dt[:, 0] = 0.26 * tpos[:, 0] * zygo
    dt[:, 1] = 0.010 * zygo
    out["head.cheek.width"] = ("bone", 100.0, bone_from_surface(dt, None))

    # ------------------------------------------------------------------
    # 18-22. Eye & Orbit (bone layer)
    # ------------------------------------------------------------------
    # 18. head.eye.size: radial orbital rim expansion around each eye center
    dt = np.zeros_like(tpos)
    for ec, ws in ((eye_l_c, w_sock_l), (eye_r_c, w_sock_r)):
        rel = tpos - ec
        dist = np.linalg.norm(rel, axis=1, keepdims=True)
        ring = ws[:, None] * (1.0 - smoothstep(0.06, 0.155, dist, dtype=np.float64))
        dt += 0.26 * rel * ring
    out["head.eye.size"] = ("bone", 100.0, bone_from_surface(dt, None))

    # 19. head.eye.spacing: interorbital lateral +/-X translation of sockets & brows
    dt = np.zeros_like(tpos)
    sp_mask = np.maximum(w_sock, 0.65 * w_brow) * (1.0 - smoothstep(0.18, 0.25, np.abs(tpos[:, 0]), dtype=np.float64))
    dt[:, 0] = 0.024 * np.sign(tpos[:, 0]) * smoothstep(0.01, 0.06, np.abs(tpos[:, 0]), dtype=np.float64) * sp_mask
    out["head.eye.spacing"] = ("bone", 100.0, bone_from_surface(dt, None))

    # 20. head.eye.forwardness: orbital plane convergence (+100 = frontal predator yaw)
    dt = np.zeros_like(tpos)
    for sgn, ec, ws in ((1.0, eye_l_c, w_sock_l), (-1.0, eye_r_c, w_sock_r)):
        # Rotate lateral orbital rim forward (+Y) and slightly medial around eye center
        R_yaw = rodriguez_rot(np.array([0.0, 0.0, 1.0]), -sgn * np.deg2rad(14.0))
        rel = tpos - ec
        rot_delta = (rel @ R_yaw.T) - rel
        dist = np.linalg.norm(rel, axis=1, keepdims=True)
        ring = ws[:, None] * (1.0 - smoothstep(0.08, 0.16, dist, dtype=np.float64))
        dt += rot_delta * ring
    out["head.eye.forwardness"] = ("bone", 100.0, bone_from_surface(dt, None))

    # 21. head.orbit.height: vertical Z shift of entire orbital socket + brow
    dt = np.zeros_like(tpos)
    oh_mask = np.maximum(w_sock, 0.7 * w_brow)
    dt[:, 2] = 0.032 * oh_mask
    out["head.orbit.height"] = ("bone", 100.0, bone_from_surface(dt, None))

    # 22. head.orbit.rise: superior orbital rim arch opening upward (+Z)
    dt = np.zeros_like(tpos)
    sup_rim = w_sock * smoothstep(eye_l_c[2] - 0.005, eye_l_c[2] + 0.055, tpos[:, 2], dtype=np.float64)
    dt[:, 2] = 0.030 * sup_rim
    out["head.orbit.rise"] = ("bone", 100.0, bone_from_surface(dt, None))

    # ------------------------------------------------------------------
    # 23-28. Brow Vector (bone, muscle, & tissue layers; brow-study.md)
    # ------------------------------------------------------------------
    brow_band = (
        w_brow
        * np.exp(-((tpos[:, 2] - (eye_l_c[2] + 0.065)) / 0.055) ** 2)
        * smoothstep(0.01, 0.11, tpos[:, 1], dtype=np.float64)
    )

    # 23. head.brow.projection (range [-50, +150], unit_scale 150.0, bone layer)
    dt = np.zeros_like(tpos)
    dt[:, 1] = 0.030 * brow_band
    dt[:, 2] = -0.004 * brow_band
    out["head.brow.projection"] = ("bone", 150.0, bone_from_surface(dt, None))

    # 24. head.brow.thickness (bone layer: vertical torus chord thickness)
    dt = np.zeros_like(tpos)
    crest_z = eye_l_c[2] + 0.065
    dt[:, 2] = 0.016 * np.tanh((tpos[:, 2] - crest_z) / 0.03) * brow_band + 0.008 * brow_band
    dt[:, 1] = 0.008 * brow_band
    out["head.brow.thickness"] = ("bone", 100.0, bone_from_surface(dt, None))

    # 25. head.brow.continuity (bone layer: medial glabellar bridge across midline)
    dt = np.zeros_like(tpos)
    glabella = (
        np.exp(-(tpos[:, 0] / 0.085) ** 2)
        * np.exp(-((tpos[:, 2] - (eye_l_c[2] + 0.060)) / 0.065) ** 2)
        * smoothstep(0.00, 0.14, tpos[:, 1], dtype=np.float64)
    )
    dt[:, 1] = 0.014 * glabella
    dt[:, 2] = 0.004 * glabella
    out["head.brow.continuity"] = ("bone", 100.0, bone_from_surface(lap_smooth_field(dt, tedges, 6), None))

    # 26. head.brow.shelf (bone-led layer: lateral supraorbital ledge + supratoral sulcus)
    dt = np.zeros_like(tpos)
    lat_wing = brow_band * smoothstep(0.06, 0.14, np.abs(tpos[:, 0]), dtype=np.float64)
    sulcus = (
        w_brow
        * smoothstep(eye_l_c[2] + 0.085, eye_l_c[2] + 0.135, tpos[:, 2], dtype=np.float64)
        * (1.0 - smoothstep(eye_l_c[2] + 0.15, eye_l_c[2] + 0.20, tpos[:, 2], dtype=np.float64))
    )
    dt[:, 0] = 0.014 * np.sign(tpos[:, 0]) * lat_wing
    dt[:, 1] = 0.018 * lat_wing - 0.007 * sulcus
    dt[:, 2] = -0.005 * sulcus
    out["head.brow.shelf"] = ("bone", 100.0, bone_from_surface(dt, None))

    # 27. head.brow.position (muscle/tissue layer: vertical brow-line offset without bone rim move)
    dt_pos = np.zeros_like(tpos)
    dt_pos[:, 2] = 0.016 * brow_band
    dt_pos = spatial_smooth_field(tpos, symmetrize_x(tpos, dt_pos), sigma=0.032)
    dt_pos = lap_smooth_field(dt_pos, tedges, 3)
    out["head.brow.position"] = (
        "muscle",
        100.0,
        {
            "Muscles": (dt_pos[mu_vid] * 0.5).astype(np.float64),
            "TissueHead": dt_pos.astype(np.float64),
        },
    )

    # 28. head.brow.scowl (muscle layer: corrugator medial-downward brow knit + temporalis tension)
    dt_scowl = np.zeros_like(tpos)
    med_brow = (
        w_brow
        * (1.0 - smoothstep(0.05, 0.15, np.abs(tpos[:, 0]), dtype=np.float64))
        * np.exp(-((tpos[:, 2] - (eye_l_c[2] + 0.055)) / 0.05) ** 2)
        * smoothstep(0.02, 0.12, tpos[:, 1], dtype=np.float64)
    )
    dt_scowl[:, 2] = -0.016 * med_brow
    dt_scowl[:, 0] = -0.010 * np.sign(tpos[:, 0]) * smoothstep(0.015, 0.05, np.abs(tpos[:, 0]), dtype=np.float64) * med_brow
    dt_scowl[:, 1] = 0.007 * med_brow
    dt_scowl = spatial_smooth_field(tpos, symmetrize_x(tpos, dt_scowl), sigma=0.034)
    dt_scowl = lap_smooth_field(dt_scowl, tedges, 3)
    mu_bulge = spatial_smooth_field(head.meshes["Muscles"].positions, tnor[mu_vid] * 0.0030, sigma=0.035)
    out["head.brow.scowl"] = (
        "muscle",
        100.0,
        {
            "Muscles": mu_bulge.astype(np.float64),
            "TissueHead": dt_scowl.astype(np.float64),
        },
    )

    # 29. head.brow.padding (tissue layer: supraorbital soft-tissue pad along outward normal)
    dt_pad = spatial_smooth_field(tpos, tnor * (0.012 * brow_band[:, None]), sigma=0.036)
    dt_pad = lap_smooth_field(symmetrize_x(tpos, dt_pad), tedges, 3)
    out["head.brow.padding"] = (
        "tissue",
        100.0,
        {"TissueHead": dt_pad.astype(np.float64)},
    )

    # ------------------------------------------------------------------
    # 30. Cheek / Neck Ruff (tissue layer)
    # ------------------------------------------------------------------
    ruff_t = (
        np.maximum(w_cheek, 0.6 * w_cran)
        * (1.0 - smoothstep(-0.02, 0.14, tpos[:, 1], dtype=np.float64))
        * (1.0 - smoothstep(0.00, 0.14, tpos[:, 2], dtype=np.float64))
        * smoothstep(0.08, 0.18, np.abs(tpos[:, 0]), dtype=np.float64)
        * neck_keep_t
    )
    dt_ruff = spatial_smooth_field(tpos, tnor * (0.032 * ruff_t[:, None]), sigma=0.038)
    dt_ruff[:, 0] += 0.020 * np.sign(tpos[:, 0]) * ruff_t
    dt_ruff = lap_smooth_field(symmetrize_x(tpos, dt_ruff), tedges, 4)

    ruff_j = (
        (1.0 - smoothstep(-0.02, 0.14, jpos[:, 1], dtype=np.float64))
        * smoothstep(0.08, 0.18, np.abs(jpos[:, 0]), dtype=np.float64)
        * neck_keep_j
        * lip_keep_j
    )
    dj_ruff = spatial_smooth_field(jpos, jnor * (0.022 * ruff_j[:, None]), sigma=0.038)
    dj_ruff[:, 0] += 0.014 * np.sign(jpos[:, 0]) * ruff_j
    dj_ruff = lap_smooth_field(symmetrize_x(jpos, dj_ruff), jedges, 4)
    out["head.ruff.volume"] = (
        "tissue",
        100.0,
        {
            "TissueHead": dt_ruff.astype(np.float64),
            "Jaw": dj_ruff.astype(np.float64),
        },
    )

    # ------------------------------------------------------------------
    # 31-37. Ears (bone/cartilage layer over Ear_L & Ear_R)
    # ------------------------------------------------------------------
    base_l = el_pos[gel["EarBase_L"]].mean(axis=0)
    tip_idx_l = gel["EarTip_L"]
    tip_l = el_pos[np.argmax(np.linalg.norm(el_pos - base_l, axis=1))]
    ear_ax = tip_l - base_l
    ear_len = float(np.linalg.norm(ear_ax))
    ear_u = ear_ax / ear_len
    rel_el = el_pos - base_l
    s_along = (rel_el @ ear_u) / ear_len  # 0 at base .. 1 at tip
    s_clamp = np.clip(s_along, 0.0, 1.0)
    perp_el = rel_el - np.outer(rel_el @ ear_u, ear_u)
    # Chord axis (mostly along Y/X perpendicular to ear normal)
    _, _, vt_ear = np.linalg.svd(perp_el, full_matrices=False)
    chord_u = vt_ear[0]
    w_tip_l = group_weight(el_pos, tip_idx_l, el_edges, 0.045, 3)
    pin_base = smoothstep(0.06, 0.34, s_clamp, dtype=np.float64)

    def ear_pack(dl_raw: np.ndarray) -> tuple[str, float, dict[str, np.ndarray]]:
        dl_sm = spatial_smooth_field(el_pos, dl_raw, sigma=0.028)
        dl_sm = lap_smooth_field(dl_sm, el_edges, 2)
        dl, dr = symmetrize_ear_pair(el_pos, er_pos, dl_sm)
        return ("bone", 100.0, {"Ear_L": dl, "Ear_R": dr})

    # 31. head.ear.length: elongation along ear axis
    dl = np.outer(s_clamp * pin_base * 0.16, ear_u)
    out["head.ear.length"] = ear_pack(dl)

    # 32. head.ear.width: chordwise pinna flare
    chord_coord = perp_el @ chord_u
    bell = np.sin(np.pi * np.clip(s_clamp, 0.0, 0.95)) * pin_base
    dl = np.outer(0.42 * chord_coord * bell, chord_u)
    out["head.ear.width"] = ear_pack(dl)

    # 33. head.ear.base_height: vertical Z placement of entire ear
    dl = np.zeros_like(el_pos)
    dl[:, 2] = 0.045
    out["head.ear.base_height"] = ear_pack(dl)

    # 34. head.ear.spread: lateral ab/adduction around EarBase (+100 = flared outward +X/-Z)
    R_spread = rodriguez_rot(np.array([0.0, 1.0, 0.0]), np.deg2rad(28.0))
    dl = ((rel_el @ R_spread.T) - rel_el) * pin_base[:, None]
    out["head.ear.spread"] = ear_pack(dl)

    # 35. head.ear.tilt: anterior/posterior pitch around EarBase (+100 = pitched forward +Y)
    R_tilt = rodriguez_rot(np.array([-1.0, 0.0, 0.0]), np.deg2rad(24.0))
    dl = ((rel_el @ R_tilt.T) - rel_el) * pin_base[:, None]
    out["head.ear.tilt"] = ear_pack(dl)

    # 36. head.ear.tip_point: +100 = pointed lynx/fox tip, -100 = rounded bear/lion tip
    tip_taper = smoothstep(0.50, 0.96, s_clamp, dtype=np.float64) * np.maximum(w_tip_l, 0.5 * pin_base)
    dl = -0.45 * perp_el * tip_taper[:, None] + np.outer(0.025 * tip_taper, ear_u)
    out["head.ear.tip_point"] = ear_pack(dl)

    # 37. head.ear.tip_height: distal ear tip vertical lift/droop
    dl = np.zeros_like(el_pos)
    dl[:, 2] = 0.11 * (s_clamp ** 1.6) * pin_base
    out["head.ear.tip_height"] = ear_pack(dl)

    return out


def _calibrate_single_mesh_field(
    pos: np.ndarray,
    tris: np.ndarray,
    edges: np.ndarray,
    delta: np.ndarray,
    unit_scale: float,
    rmin: float,
    rmax: float,
    min_dot: float = 0.02,
    symmetric_x: bool = True,
) -> np.ndarray:
    from core.geometry import face_normals

    base_n = face_normals(pos, tris)
    work = delta.copy()
    if symmetric_x:
        mir = pos.copy()
        mir[:, 0] *= -1.0
        d2 = np.sum((pos[:, None, :] - mir[None, :, :]) ** 2, axis=2)
        partner = np.argmin(d2, axis=1)
        valid_p = np.sqrt(d2[np.arange(len(pos)), partner]) < 1e-3
    else:
        partner = None
        valid_p = None

    att = np.ones(len(pos), dtype=np.float64)
    for _ in range(120):
        bad = np.zeros(len(pos), dtype=bool)
        cur = work * att[:, None]
        for pole in (rmin, rmax):
            w = pole / unit_scale
            dots = np.einsum("ij,ij->i", base_n, face_normals(pos + w * cur, tris))
            if np.any(dots < min_dot):
                bad[tris[dots < min_dot].ravel()] = True
        if not np.any(bad):
            break
        if partner is not None and valid_p is not None:
            bad = bad | (bad[partner] & valid_p)
        nbr = np.zeros_like(bad)
        if len(edges):
            nbr[edges[bad[edges].any(axis=1)].ravel()] = True
        if partner is not None and valid_p is not None:
            nbr = nbr | (nbr[partner] & valid_p)
        att[bad] *= 0.75
        att[nbr & ~bad] *= 0.90
    return work * np.clip(att, 0.0, 1.0)[:, None]


def calibrate_bidirectional_field(
    head: BasePackage,
    unit_scale: float,
    mesh_deltas: dict[str, np.ndarray],
    rmin: float,
    rmax: float,
    min_dot: float = 0.02,
) -> dict[str, np.ndarray]:
    """Calibrate each mesh's field independently across [rmin, rmax] so inward
    Skull/SkullMandible curvature pockets stay 100% flip-free without starving
    exterior TissueHead/Jaw displacement."""
    repaired = {k: v.copy() for k, v in mesh_deltas.items()}
    sk_vid = head.layer_maps["skull_to_tissue_vid"]
    mu_vid = head.layer_maps["muscles_to_tissue_vid"]

    # 1. TissueHead, Skull, and Muscles
    if any(k in repaired for k in ("Skull", "Muscles", "TissueHead")):
        th = head.meshes["TissueHead"]
        sk = head.meshes["Skull"]
        mu = head.meshes["Muscles"]
        n_th = len(th.positions)

        # Desired full exterior TissueHead delta before underlayer pocket attenuation
        cnt = (np.bincount(sk_vid, minlength=n_th) + np.bincount(mu_vid, minlength=n_th)).astype(np.float64)
        acc_raw = np.zeros_like(th.positions)
        if "Skull" in repaired:
            np.add.at(acc_raw, sk_vid, repaired["Skull"])
        if "Muscles" in repaired:
            np.add.at(acc_raw, mu_vid, repaired["Muscles"])
        th_desired = (acc_raw / cnt[:, None]) + repaired.get("TissueHead", 0.0)
        th_cal = _calibrate_single_mesh_field(
            th.positions, th.triangles, th.edges, th_desired, unit_scale, rmin, rmax, min_dot
        )

        acc_cal = np.zeros_like(th.positions)
        if "Skull" in repaired:
            repaired["Skull"] = _calibrate_single_mesh_field(
                sk.positions, sk.triangles, sk.edges, repaired["Skull"], unit_scale, rmin, rmax, min_dot
            )
            np.add.at(acc_cal, sk_vid, repaired["Skull"])
        if "Muscles" in repaired:
            repaired["Muscles"] = _calibrate_single_mesh_field(
                mu.positions, mu.triangles, mu.edges, repaired["Muscles"], unit_scale, rmin, rmax, min_dot
            )
            np.add.at(acc_cal, mu_vid, repaired["Muscles"])

        th_from_under = acc_cal / cnt[:, None]
        th_res = th_cal - th_from_under
        if np.max(np.abs(th_res)) > 1e-8:
            repaired["TissueHead"] = th_res.astype(np.float64)
        elif "TissueHead" in repaired:
            repaired["TissueHead"] = th_res.astype(np.float64)

    # 2. Jaw & SkullMandible
    if any(k in repaired for k in ("SkullMandible", "Jaw")):
        jw = head.meshes["Jaw"]
        skm = head.meshes["SkullMandible"]
        jw_desired = repaired.get("SkullMandible", 0.0) + repaired.get("Jaw", np.zeros_like(jw.positions))
        jw_cal = _calibrate_single_mesh_field(
            jw.positions, jw.triangles, jw.edges, jw_desired, unit_scale, rmin, rmax, min_dot
        )
        skm_cal = np.zeros_like(skm.positions)
        if "SkullMandible" in repaired:
            skm_cal = _calibrate_single_mesh_field(
                skm.positions, skm.triangles, skm.edges, repaired["SkullMandible"], unit_scale, rmin, rmax, min_dot
            )
            repaired["SkullMandible"] = skm_cal
        jw_res = jw_cal - skm_cal
        if np.max(np.abs(jw_res)) > 1e-8 or "Jaw" in repaired:
            repaired["Jaw"] = jw_res.astype(np.float64)

    # 3. Ear_L & Ear_R
    if "Ear_L" in repaired:
        el = head.meshes["Ear_L"]
        er = head.meshes["Ear_R"]
        dl_cal = _calibrate_single_mesh_field(
            el.positions, el.triangles, el.edges, repaired["Ear_L"], unit_scale, rmin, rmax, min_dot, symmetric_x=False
        )
        dl, dr = symmetrize_ear_pair(el.positions, er.positions, dl_cal)
        repaired["Ear_L"] = dl
        repaired["Ear_R"] = dr

    return repaired


def verify_forward_flips(
    head: BasePackage,
    layer: str,
    unit_scale: float,
    mesh_deltas: dict[str, np.ndarray],
    test_val: float,
) -> tuple[int, float]:
    """Evaluate one slider at ``test_val`` through forward layer reconstruction
    and verify 0 flipped faces across TissueHead, Jaw, Ear_L, Ear_R, Skull,
    Muscles, and SkullMandible."""
    w = test_val / unit_scale
    sk_pos = head.meshes["Skull"].positions + w * mesh_deltas.get("Skull", 0.0)
    mu_pos = head.meshes["Muscles"].positions + w * mesh_deltas.get("Muscles", 0.0)
    skm_pos = head.meshes["SkullMandible"].positions + w * mesh_deltas.get("SkullMandible", 0.0)

    sk_vid = head.layer_maps["skull_to_tissue_vid"]
    mu_vid = head.layer_maps["muscles_to_tissue_vid"]
    th_rest = head.meshes["TissueHead"].positions
    acc = np.zeros_like(th_rest)
    cnt = np.zeros(len(th_rest), dtype=np.float64)
    np.add.at(acc, sk_vid, sk_pos + head.layer_maps["skull_to_tissue_offset"])
    np.add.at(cnt, sk_vid, 1.0)
    np.add.at(acc, mu_vid, mu_pos + head.layer_maps["muscles_to_tissue_offset"])
    np.add.at(cnt, mu_vid, 1.0)
    th_pos = acc / cnt[:, None]
    if "TissueHead" in mesh_deltas:
        th_pos = th_pos + w * mesh_deltas["TissueHead"]

    jaw_pos = skm_pos + head.layer_maps["mandible_to_jaw_offset"]
    if "Jaw" in mesh_deltas:
        jaw_pos = jaw_pos + w * mesh_deltas["Jaw"]

    el_pos = head.meshes["Ear_L"].positions + w * mesh_deltas.get("Ear_L", 0.0)
    er_pos = head.meshes["Ear_R"].positions + w * mesh_deltas.get("Ear_R", 0.0)

    deformed = {
        "TissueHead": th_pos,
        "Jaw": jaw_pos,
        "Ear_L": el_pos,
        "Ear_R": er_pos,
        "Skull": sk_pos,
        "Muscles": mu_pos,
        "SkullMandible": skm_pos,
    }
    total_flips = 0
    max_disp = 0.0
    for mname, dpos in deformed.items():
        mpart = head.meshes[mname]
        total_flips += count_flips(mpart.positions, dpos, mpart.triangles)
        disp = float(np.linalg.norm(dpos - mpart.positions, axis=1).max())
        max_disp = max(max_disp, disp)
    return total_flips, max_disp


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--base-id",
        default="base-head-v5",
        help="Head base package id to generate 37 head.* instance packs for (default: base-head-v5).",
    )
    args = ap.parse_args()
    base_id: str = args.base_id

    INSTANCES_DIR.mkdir(parents=True, exist_ok=True)
    bases = BaseRegistry(BASES_DIR)
    head = bases.load(base_id)

    head_slider_files = sorted(SLIDERS_DIR.glob("head.*.json"))
    assert len(head_slider_files) == 37, f"expected 37 head.*.json files, got {len(head_slider_files)}"

    fields = build_all_37_fields(head)
    expected_ids = {p.stem for p in head_slider_files}
    assert set(fields.keys()) == expected_ids, (
        f"mismatch between built fields and slider records: "
        f"missing={expected_ids - set(fields)}, extra={set(fields) - expected_ids}"
    )

    for path in head_slider_files:
        rec = json.loads(path.read_text(encoding="utf-8"))
        sid = rec["id"]
        layer, unit_scale, mesh_deltas = fields[sid]
        rmin = float(rec["range"]["min"])
        rmax = float(rec["range"]["max"])
        mesh_deltas = calibrate_bidirectional_field(head, unit_scale, mesh_deltas, rmin, rmax)

        flips_pos, disp_max = verify_forward_flips(head, layer, unit_scale, mesh_deltas, rmax)
        flips_neg, _ = verify_forward_flips(head, layer, unit_scale, mesh_deltas, rmin)
        flips_25, disp_25 = verify_forward_flips(head, layer, unit_scale, mesh_deltas, 25.0)
        if flips_pos or flips_neg or flips_25:
            raise RuntimeError(
                f"{sid}: fold gate failed on {base_id} "
                f"(flips@{rmax}={flips_pos}, flips@{rmin}={flips_neg}, flips@+25={flips_25})"
            )
        if disp_25 <= 1e-5:
            raise RuntimeError(f"{sid}: zero displacement at +25 ({disp_25})")

        pack_name = f"{sid}__{base_id}.npz"
        pack_path = INSTANCES_DIR / pack_name
        npz_payload: dict[str, np.ndarray] = {
            "unit_scale": np.float64(unit_scale),
        }
        for mname, arr in sorted(mesh_deltas.items()):
            assert arr.dtype == np.float64, f"{sid}/{mname}: expected float64, got {arr.dtype}"
            npz_payload[f"delta__{mname}"] = arr
        # Uncompressed savez keeps float64 arrays sub-millisecond to load
        np.savez(pack_path, **npz_payload)

        # Preserve strict provenance ("build (own derivation from published craniometry)")
        assert str(rec.get("provenance", {}).get("licence", "")).startswith("build"), (
            f"{sid}: unexpected provenance licence {rec.get('provenance')}"
        )
        rec.setdefault("instances", {})[base_id] = {
            "layer": layer,
            "unit_scale": unit_scale,
            "arrays": {
                "pack": str(pack_path.relative_to(WS)),
                "meshes": sorted(mesh_deltas.keys()),
            },
            "qa": {
                f"flips_at_{int(rmax):+d}": flips_pos,
                f"flips_at_{int(rmin):+d}": flips_neg,
                "disp_max_m": round(disp_max, 6),
                "disp_at_+25_m": round(disp_25, 6),
            },
        }
        path.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")

    print(f"Generated and verified {len(fields)} float64 head.* instance packs on {base_id} (0 flips).")


if __name__ == "__main__":
    main()
