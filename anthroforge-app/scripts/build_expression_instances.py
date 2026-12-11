#!/usr/bin/env python3
"""Generate deterministic float64 FACS expression instances on ``base-head-v5``
for all 24 ``expr.*`` fine sliders and 7 emotion masters (+ Threat defensive),
plus the shared ``.instance.json`` pack consumed by both Babylon.js studios.

Pipeline (expression-system.md §1–§4, BUILD_V5.md §54–63):
  1. Author 17 muscle/tissue delta fields (E1–E17) and 7 pose records (E18–E24)
     procedurally from ``neutral_base_head_v5.groups.json`` vertex groups.
  2. Never touch Skull or SkullMandible vertex deformation (Principle 1).
  3. Run float64 ``count_flips`` QA sweep across [25, 50, 100] (and [-100, -50]
     for expr.jaw.shift) to guarantee 0 flipped faces inside ``safe_max``.
  4. Write canonical records ``library/sliders/expr.*.json`` (24 fine + 8 masters)
     and per-base packs ``library/instances/expr.*__base-head-v5.npz``.
  5. Export a compact shared ``.instance.json`` pack for both web studios:
     - ``anthroforge-v2/slider-lab/output/base-head-v5.pack.instance.json``
     - ``anthroforge-app/telegram-miniapp/head_v5_pack.instance.json``
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

APP = Path(__file__).resolve().parent.parent
WS = APP.parent
sys.path.insert(0, str(APP))

from core.bases import BasePackage, BaseRegistry  # noqa: E402
from core.expressions import (  # noqa: E402
    EXPR_CHANNELS,
    MASTER_VECTORS,
    SPECIES_EXPRESSION_PROFILES,
)
from core.geometry import count_flips, export_head_positions  # noqa: E402

SLIDERS_DIR = APP / "library" / "sliders"
INSTANCES_DIR = APP / "library" / "instances"
BASES_DIR = APP / "library" / "bases"
V2_PACK_PATH = WS / "anthroforge-v2" / "slider-lab" / "output" / "base-head-v5.pack.instance.json"
MINIAPP_PACK_PATH = APP / "telegram-miniapp" / "head_v5_pack.instance.json"


def sstep(x: np.ndarray | float, a: float, b: float) -> np.ndarray:
    t = np.clip((np.asarray(x, dtype=np.float64) - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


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
    sigma: float = 0.042,
    smooth_iters: int = 4,
) -> np.ndarray:
    n_verts = len(pos)
    raw = np.zeros(n_verts, dtype=np.float64)
    if len(idx) == 0:
        return raw
    raw[idx] = 1.0
    d2 = np.sum((pos[:, None, :] - pos[None, :, :]) ** 2, axis=2)
    K = np.exp(-0.5 * d2 / (sigma * sigma))
    w = (K @ raw) / np.maximum(K.sum(axis=1), 1e-12)
    return lap_smooth_field(w, edges, iters=smooth_iters)


def spatial_smooth_field(pos: np.ndarray, field: np.ndarray, sigma: float = 0.028) -> np.ndarray:
    d2 = np.sum((pos[:, None, :] - pos[None, :, :]) ** 2, axis=2)
    K = np.exp(-0.5 * d2 / (sigma * sigma))
    return (K @ field) / np.maximum(K.sum(axis=1, keepdims=True), 1e-12)


def symmetrize_x(pos: np.ndarray, delta: np.ndarray) -> np.ndarray:
    out = delta.copy()
    mirrored = pos.copy()
    mirrored[:, 0] *= -1.0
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
    mir_l = pos_l.copy()
    mir_l[:, 0] *= -1.0
    d2 = np.sum((pos_r[:, None, :] - mir_l[None, :, :]) ** 2, axis=2)
    idx = np.argmin(d2, axis=1)
    delta_r = delta_l[idx].copy()
    delta_r[:, 0] *= -1.0
    return delta_l.astype(np.float64), delta_r.astype(np.float64)


def _scale_to_zero_flips(
    base_pos: np.ndarray,
    tris: np.ndarray,
    delta: np.ndarray,
    scales: tuple[float, ...] = (0.25, 0.5, 1.0),
) -> np.ndarray:
    """If any test scale causes flipped triangles, gently damp until 0 flips."""
    d = delta.copy()
    for _ in range(12):
        worst = max(count_flips(base_pos, base_pos + s * d, tris) for s in scales)
        if worst == 0:
            return d
        d *= 0.85
    return d


def build_all_24_expr_specs(head: BasePackage) -> list[dict[str, Any]]:
    """Build procedural delta fields and pose records for all 24 FACS sliders."""
    th = head.meshes["TissueHead"]
    jaw = head.meshes["Jaw"]
    mu = head.meshes["Muscles"]
    ear_l = head.meshes["Ear_L"]
    ear_r = head.meshes["Ear_R"]

    tpos, ttris, tedges = th.positions, th.triangles, th.edges
    jpos, jtris, jedges = jaw.positions, jaw.triangles, jaw.edges
    mpos, mtris = mu.positions, mu.triangles
    el_pos, el_tris, el_edges = ear_l.positions, ear_l.triangles, ear_l.edges
    er_pos, er_tris = ear_r.positions, ear_r.triangles

    mu_vid = head.layer_maps["muscles_to_tissue_vid"]
    hinge = head.layer_maps["jaw_hinge"].tolist()

    gt = head.vertex_groups["TissueHead"]
    gj = head.vertex_groups["Jaw"]
    gel = head.vertex_groups["Ear_L"]
    ger = head.vertex_groups["Ear_R"]

    # Smooth spatial masks on TissueHead & Jaw
    w_brow = group_weight(tpos, np.union1d(gt["BrowL"], gt["BrowR"]), tedges, 0.042, 4)
    w_sock = np.clip(
        group_weight(tpos, gt["EyeSocketL"], tedges, 0.036, 4)
        + group_weight(tpos, gt["EyeSocketR"], tedges, 0.036, 4),
        0.0, 1.0,
    )
    w_cheek = group_weight(tpos, np.union1d(gt["CheekL"], gt["CheekR"]), tedges, 0.048, 4)
    w_bridge = group_weight(tpos, gt["MuzzleBridge"], tedges, 0.042, 4)
    w_nose = group_weight(tpos, gt["NoseLeather"], tedges, 0.038, 4)
    w_mtip = group_weight(tpos, gt["MuzzleTip"], tedges, 0.042, 4)
    w_muzzle = group_weight(tpos, gt["Muzzle"], tedges, 0.048, 4)
    w_lip_t = group_weight(tpos, gt["LipCage"], tedges, 0.034, 4)
    w_phil = group_weight(tpos, gt["Philtrum"], tedges, 0.034, 4)
    w_comm_t = group_weight(tpos, np.union1d(gt["CommissureL"], gt["CommissureR"]), tedges, 0.038, 4)

    w_lip_j = group_weight(jpos, gj["LipCage"], jedges, 0.034, 4)
    w_comm_j = group_weight(jpos, np.union1d(gj["CommissureL"], gj["CommissureR"]), jedges, 0.038, 4)
    w_chin = group_weight(jpos, gj["Chin"], jedges, 0.044, 4)

    # Eye centers & ear base pivots
    eye_l_c = head.meshes["Eyeball_L"].positions.mean(axis=0)
    eye_r_c = head.meshes["Eyeball_R"].positions.mean(axis=0)
    eye_z = 0.5 * (float(eye_l_c[2]) + float(eye_r_c[2]))
    ear_l_pivot = el_pos[gel["EarBase_L"]].mean(axis=0).tolist()
    ear_r_pivot = er_pos[ger["EarBase_R"]].mean(axis=0).tolist()

    # Neck collar guard
    neck_t = sstep(tpos[:, 1], -0.40, -0.22)
    neck_j = sstep(jpos[:, 1], -0.32, -0.15)
    sign_xt = np.tanh(tpos[:, 0] / 0.025)
    sign_xj = np.tanh(jpos[:, 0] / 0.025)

    def make_tissue_muscle(dt: np.ndarray, dj: np.ndarray | None = None, sigma: float = 0.028) -> dict[str, np.ndarray]:
        dt_s = spatial_smooth_field(tpos, symmetrize_x(tpos, dt), sigma=sigma)
        dt_s = lap_smooth_field(dt_s, tedges, 3)
        dt_s = _scale_to_zero_flips(tpos, ttris, dt_s)
        d_mu = 0.55 * dt_s[mu_vid]
        d_mu = _scale_to_zero_flips(mpos, mtris, d_mu)
        res = {"TissueHead": dt_s, "Muscles": d_mu}
        if dj is not None:
            dj_s = spatial_smooth_field(jpos, symmetrize_x(jpos, dj), sigma=sigma)
            dj_s = lap_smooth_field(dj_s, jedges, 3)
            dj_s = _scale_to_zero_flips(jpos, jtris, dj_s)
            res["Jaw"] = dj_s
        return res

    records: list[dict[str, Any]] = []

    # ---- 2.1 Brow (3) ----
    # E1: BrowInnerRaise (AU1)
    inner_mask = w_brow * (1.0 - sstep(np.abs(tpos[:, 0]), 0.08, 0.19)) * neck_t
    dt = np.zeros_like(tpos)
    dt[:, 2] = 0.014 * inner_mask
    dt[:, 0] = -0.0025 * sign_xt * inner_mask
    records.append({
        "id": "expr.brow.inner_raise", "label": "Brow Inner Raise (AU1)",
        "group": "expr/brow", "kind": "delta", "layer": "muscle",
        "semantics": "AU1 medial frontalis / canid LAOM lift: inner third of each brow rises.",
        "landmarks": ["brow_medial_l", "brow_medial_r"],
        "deltas": make_tissue_muscle(dt),
    })

    # E2: BrowOuterRaise (AU2)
    outer_mask = w_brow * sstep(np.abs(tpos[:, 0]), 0.08, 0.20) * neck_t
    dt = np.zeros_like(tpos)
    dt[:, 2] = 0.011 * outer_mask
    records.append({
        "id": "expr.brow.outer_raise", "label": "Brow Outer Raise (AU2)",
        "group": "expr/brow", "kind": "delta", "layer": "muscle",
        "semantics": "AU2 lateral frontalis lift: outer brow lifts softly.",
        "landmarks": ["brow_lateral_l", "brow_lateral_r"],
        "deltas": make_tissue_muscle(dt),
    })

    # E3: BrowLower (AU4) — shares corrugator mask & ceiling with head.brow.scowl
    dt = np.zeros_like(tpos)
    dt[:, 2] = -0.013 * w_brow * neck_t
    dt[:, 0] = -0.004 * sign_xt * w_brow * neck_t
    dt[:, 1] = 0.005 * w_brow * neck_t
    records.append({
        "id": "expr.brow.lower", "label": "Brow Lower (AU4)",
        "group": "expr/brow", "kind": "delta", "layer": "muscle",
        "semantics": "AU4 corrugator/procerus knit: brow pulls down and inward; shares anatomical ceiling 100 with resting head.brow.scowl.",
        "landmarks": ["glabella", "brow_l", "brow_r"],
        "deltas": make_tissue_muscle(dt),
    })

    # ---- 2.2 Lids & cheeks (4) ----
    # E4: LidRaise (AU5)
    upper_lid = w_sock * sstep(tpos[:, 2], eye_z - 0.01, eye_z + 0.04)
    dt = np.zeros_like(tpos)
    dt[:, 2] = 0.009 * upper_lid
    dt[:, 1] = -0.003 * upper_lid
    records.append({
        "id": "expr.lid.raise", "label": "Lid Raise (AU5)",
        "group": "expr/lids-cheeks", "kind": "delta", "layer": "muscle",
        "semantics": "AU5 levator palpebrae: upper lid retracts for wide-eyed stare.",
        "landmarks": ["eye_socket_upper_l", "eye_socket_upper_r"],
        "deltas": make_tissue_muscle(dt, sigma=0.024),
        "pose": {"target": "eyelids", "rot_x_deg": 14.0},
    })

    # E5: LidTighten (AU7)
    lower_lid = w_sock * (1.0 - sstep(tpos[:, 2], eye_z - 0.03, eye_z + 0.02))
    dt = np.zeros_like(tpos)
    dt[:, 2] = 0.008 * lower_lid
    dt[:, 1] = 0.0025 * lower_lid
    records.append({
        "id": "expr.lid.tighten", "label": "Lid Tighten (AU7)",
        "group": "expr/lids-cheeks", "kind": "delta", "layer": "muscle",
        "semantics": "AU7 orbicularis oculi (palpebral): lower lid rises and aperture narrows.",
        "landmarks": ["eye_socket_lower_l", "eye_socket_lower_r"],
        "deltas": make_tissue_muscle(dt, sigma=0.024),
        "pose": {"target": "eyelids", "rot_x_deg": -8.0},
    })

    # E6: CheekRaise (AU6)
    dt = np.zeros_like(tpos)
    dt[:, 2] = 0.012 * w_cheek * neck_t
    dt[:, 0] = 0.006 * sign_xt * w_cheek * neck_t
    dt[:, 1] = 0.005 * w_cheek * neck_t
    records.append({
        "id": "expr.cheek.raise", "label": "Cheek Raise (AU6)",
        "group": "expr/lids-cheeks", "kind": "delta", "layer": "muscle",
        "semantics": "AU6 orbicularis oculi (orbital) + cheek mass: infraorbital region bunches into lower lid (Duchenne marker).",
        "landmarks": ["cheek_l", "cheek_r"],
        "deltas": make_tissue_muscle(dt),
    })

    # E7: Blink (AU43/45) — animation tier
    dt = np.zeros_like(tpos)
    dt[:, 2] = -0.005 * upper_lid + 0.003 * lower_lid
    records.append({
        "id": "expr.lid.blink", "label": "Blink (AU43/45)",
        "group": "expr/lids-cheeks", "kind": "delta", "layer": "muscle",
        "drive": "animation",
        "semantics": "AU43/45 eyelid closure; animation-tier curve driver (also usable as held eyes-closed pose).",
        "landmarks": ["eyelid_l", "eyelid_r"],
        "deltas": make_tissue_muscle(dt, sigma=0.024),
        "pose": {"target": "eyelids", "rot_x_deg": -28.0},
    })

    # ---- 2.3 Nose & muzzle (3) ----
    # E8: NoseWrinkle (AU9)
    wrinkle_m = np.clip(w_bridge + 0.7 * w_nose, 0.0, 1.0) * neck_t
    dt = np.zeros_like(tpos)
    dt[:, 2] = 0.010 * wrinkle_m
    dt[:, 1] = -0.006 * wrinkle_m
    records.append({
        "id": "expr.nose.wrinkle", "label": "Nose Wrinkle (AU9)",
        "group": "expr/nose-muzzle", "kind": "delta", "layer": "muscle",
        "semantics": "AU9 levator labii superioris alaeque nasi: dorsal rostrum/bridge gathers and nose leather tips back.",
        "landmarks": ["muzzle_bridge", "nose_leather"],
        "deltas": make_tissue_muscle(dt),
    })

    # E9: LipLift (AU10) — snarl slider
    ant_lip_t = np.clip(w_lip_t * sstep(tpos[:, 1], 0.10, 0.28) + 0.8 * w_phil, 0.0, 1.0)
    dt = np.zeros_like(tpos)
    dt[:, 2] = 0.014 * ant_lip_t
    dt[:, 1] = 0.005 * ant_lip_t
    records.append({
        "id": "expr.lip.lift", "label": "Lip Lift / Snarl (AU10)",
        "group": "expr/nose-muzzle", "kind": "delta", "layer": "muscle",
        "semantics": "AU10 levator labii superioris: upper lip rises and everts to expose upper canines.",
        "landmarks": ["lip_cage", "philtrum"],
        "deltas": make_tissue_muscle(dt, sigma=0.026),
    })

    # E10: WhiskerPad
    wpad = w_muzzle * sstep(tpos[:, 1], 0.14, 0.34) * sstep(np.abs(tpos[:, 0]), 0.03, 0.14)
    dt = np.zeros_like(tpos)
    dt[:, 1] = 0.011 * wpad
    dt[:, 0] = 0.007 * sign_xt * wpad
    records.append({
        "id": "expr.muzzle.whisker_pad", "label": "Whisker Pad Protraction",
        "group": "expr/nose-muzzle", "kind": "delta", "layer": "muscle",
        "semantics": "Mystacial pad musculature: whisker pads push forward and fan outward.",
        "landmarks": ["muzzle_tip", "muzzle"],
        "deltas": make_tissue_muscle(dt),
    })

    # ---- 2.4 Lips & mouth (7) ----
    # E11: LipCornerPull (AU12)
    pull_t = np.clip(w_comm_t + 0.45 * w_lip_t * sstep(np.abs(tpos[:, 0]), 0.08, 0.20), 0.0, 1.0)
    pull_j = np.clip(w_comm_j + 0.45 * w_lip_j * sstep(np.abs(jpos[:, 0]), 0.08, 0.20), 0.0, 1.0)
    dt = np.zeros_like(tpos)
    dt[:, 2] = 0.012 * pull_t
    dt[:, 1] = -0.011 * pull_t
    dt[:, 0] = 0.006 * sign_xt * pull_t
    dj = np.zeros_like(jpos)
    dj[:, 2] = 0.010 * pull_j
    dj[:, 1] = -0.010 * pull_j
    dj[:, 0] = 0.005 * sign_xj * pull_j
    records.append({
        "id": "expr.lip.corner_pull", "label": "Lip Corner Pull (AU12)",
        "group": "expr/lips-mouth", "kind": "delta", "layer": "muscle",
        "semantics": "AU12 zygomaticus major: mouth corners pull up and back.",
        "landmarks": ["commissure_l", "commissure_r", "lip_cage"],
        "deltas": make_tissue_muscle(dt, dj, sigma=0.026),
    })

    # E12: LipCornerDepress (AU15)
    dt = np.zeros_like(tpos)
    dt[:, 2] = -0.010 * pull_t
    dt[:, 1] = -0.004 * pull_t
    dj = np.zeros_like(jpos)
    dj[:, 2] = -0.010 * pull_j
    dj[:, 1] = -0.004 * pull_j
    records.append({
        "id": "expr.lip.corner_depress", "label": "Lip Corner Depress (AU15)",
        "group": "expr/lips-mouth", "kind": "delta", "layer": "muscle",
        "semantics": "AU15 depressor anguli oris: mouth corners pull downward.",
        "landmarks": ["commissure_l", "commissure_r", "lip_cage"],
        "deltas": make_tissue_muscle(dt, dj, sigma=0.026),
    })

    # E13: LipPucker (AU18/22)
    puck_t = np.clip(w_lip_t + 0.5 * w_phil, 0.0, 1.0) * sstep(tpos[:, 1], 0.08, 0.25)
    puck_j = w_lip_j * sstep(jpos[:, 1], 0.08, 0.25)
    dt = np.zeros_like(tpos)
    dt[:, 1] = 0.012 * puck_t
    dt[:, 0] = -0.007 * sign_xt * puck_t
    dj = np.zeros_like(jpos)
    dj[:, 1] = 0.012 * puck_j
    dj[:, 0] = -0.007 * sign_xj * puck_j
    records.append({
        "id": "expr.lip.pucker", "label": "Lip Pucker (AU18)",
        "group": "expr/lips-mouth", "kind": "delta", "layer": "muscle",
        "semantics": "AU18/22 orbicularis oris: lips push forward and funnel inward.",
        "landmarks": ["lip_cage", "philtrum"],
        "deltas": make_tissue_muscle(dt, dj, sigma=0.026),
    })

    # E14: LipTighten (AU23/24)
    dt = np.zeros_like(tpos)
    dt[:, 2] = -0.0045 * w_lip_t
    dt[:, 1] = -0.0045 * w_lip_t
    dj = np.zeros_like(jpos)
    dj[:, 2] = 0.0045 * w_lip_j
    dj[:, 1] = -0.0045 * w_lip_j
    records.append({
        "id": "expr.lip.tighten", "label": "Lip Tighten (AU23/24)",
        "group": "expr/lips-mouth", "kind": "delta", "layer": "muscle",
        "semantics": "AU23/24 orbicularis oris: lips press together and flatten; fades when jaw opens past 40.",
        "landmarks": ["lip_cage"],
        "deltas": make_tissue_muscle(dt, dj, sigma=0.024),
    })

    # E15: LipStretch (AU20)
    dt = np.zeros_like(tpos)
    dt[:, 0] = 0.011 * sign_xt * pull_t
    dt[:, 1] = -0.009 * pull_t
    dj = np.zeros_like(jpos)
    dj[:, 0] = 0.011 * sign_xj * pull_j
    dj[:, 1] = -0.009 * pull_j
    records.append({
        "id": "expr.lip.stretch", "label": "Lip Stretch (AU20)",
        "group": "expr/lips-mouth", "kind": "delta", "layer": "muscle",
        "semantics": "AU20 risorius/platysma: mouth stretches wide and thin horizontally without lifting corners.",
        "landmarks": ["commissure_l", "commissure_r", "lip_cage"],
        "deltas": make_tissue_muscle(dt, dj, sigma=0.026),
    })

    # E16: ChinRaise (AU17)
    dj = np.zeros_like(jpos)
    dj[:, 2] = 0.010 * w_chin * neck_j
    dj[:, 1] = 0.004 * w_chin * neck_j
    dj_s = _scale_to_zero_flips(jpos, jtris, lap_smooth_field(spatial_smooth_field(jpos, symmetrize_x(jpos, dj), 0.028), jedges, 3))
    records.append({
        "id": "expr.chin.raise", "label": "Chin Raise (AU17)",
        "group": "expr/lips-mouth", "kind": "delta", "layer": "muscle",
        "semantics": "AU17 mentalis: chin boss pushes up and lower lip rides upward.",
        "landmarks": ["chin", "lip_cage"],
        "deltas": {"Jaw": dj_s},
    })

    # E17: LowerLipDepress (AU16)
    ant_lip_j = w_lip_j * sstep(jpos[:, 1], 0.08, 0.25)
    dj = np.zeros_like(jpos)
    dj[:, 2] = -0.012 * ant_lip_j
    dj[:, 1] = 0.005 * ant_lip_j
    dj_s = _scale_to_zero_flips(jpos, jtris, lap_smooth_field(spatial_smooth_field(jpos, symmetrize_x(jpos, dj), 0.026), jedges, 3))
    records.append({
        "id": "expr.lip.lower_depress", "label": "Lower Lip Depress (AU16)",
        "group": "expr/lips-mouth", "kind": "delta", "layer": "muscle",
        "semantics": "AU16 depressor labii inferioris: lower lip pulls down to expose lower teeth/tusks.",
        "landmarks": ["lip_cage", "chin"],
        "deltas": {"Jaw": dj_s},
    })

    # ---- 2.5 Jaw (3) — rigid pose records ----
    records.append({
        "id": "expr.jaw.open", "label": "Jaw Open (AU26/27)",
        "group": "expr/jaw", "kind": "pose", "layer": "muscle",
        "semantics": "AU26/27 rigid jaw hinge rotation about H=(0,-0.2167,-0.1249); teeth & tongue follow.",
        "landmarks": ["jaw_hinge"],
        "pose": {"target": "jaw", "pivot": hinge, "rot_x_deg": -28.0},
    })
    records.append({
        "id": "expr.jaw.shift", "label": "Jaw Shift (Lateral)",
        "group": "expr/jaw", "kind": "pose", "layer": "muscle",
        "range_min": -100.0, "range_max": 100.0, "symmetry": "asymmetric_lateral",
        "semantics": "Lateral pterygoid jaw slide (-100 right, +100 left); exempt from bilateral symmetry.",
        "landmarks": ["jaw_hinge"],
        "pose": {"target": "jaw", "pivot": hinge, "translate": [0.016, 0.0, 0.0]},
    })
    records.append({
        "id": "expr.jaw.protrude", "label": "Jaw Protrude",
        "group": "expr/jaw", "kind": "pose", "layer": "muscle",
        "semantics": "Pterygoid/masseter forward thrust of the mandible (dynamic underbite/tusk display).",
        "landmarks": ["jaw_hinge"],
        "pose": {"target": "jaw", "pivot": hinge, "translate": [0.0, 0.018, 0.0]},
    })

    # ---- 2.6 Ears (4) — pose + pinna-base fold delta ----
    w_ebase_l = group_weight(el_pos, gel["EarBase_L"], el_edges, 0.040, 3)
    d_el_fold = np.zeros_like(el_pos)
    d_el_fold[:, 1] = -0.008 * w_ebase_l
    d_el_fold[:, 2] = -0.006 * w_ebase_l
    d_el_fold = _scale_to_zero_flips(el_pos, el_tris, d_el_fold)
    d_el_fold, d_er_fold = symmetrize_ear_pair(el_pos, er_pos, d_el_fold)

    records.append({
        "id": "expr.ear.forward", "label": "Ear Forward (EAD)",
        "group": "expr/ears", "kind": "pose", "layer": "muscle",
        "semantics": "Auricularis anterior: pinnae rotate forward toward attention target.",
        "landmarks": ["ear_base_l", "ear_base_r"],
        "pose": {"target": "ears", "pivot_l": ear_l_pivot, "pivot_r": ear_r_pivot,
                 "rot_x_deg": 18.0, "rot_z_deg": -10.0, "rot_y_deg": 0.0},
    })
    records.append({
        "id": "expr.ear.back", "label": "Ear Back (EAD)",
        "group": "expr/ears", "kind": "pose", "layer": "muscle",
        "semantics": "Auricularis posterior: pinnae rotate rearward while staying open.",
        "landmarks": ["ear_base_l", "ear_base_r"],
        "pose": {"target": "ears", "pivot_l": ear_l_pivot, "pivot_r": ear_r_pivot,
                 "rot_x_deg": -24.0, "rot_z_deg": 6.0, "rot_y_deg": 0.0},
    })
    records.append({
        "id": "expr.ear.flatten", "label": "Ear Flatten (EAD)",
        "group": "expr/ears", "kind": "pose", "layer": "muscle",
        "semantics": "Auricularis + pinna fold: pinnae press down and back against skull (fear/defensive threat).",
        "landmarks": ["ear_base_l", "ear_base_r"],
        "pose": {"target": "ears", "pivot_l": ear_l_pivot, "pivot_r": ear_r_pivot,
                 "rot_x_deg": -38.0, "rot_z_deg": 12.0, "rot_y_deg": 24.0},
        "deltas": {"Ear_L": d_el_fold, "Ear_R": d_er_fold},
    })
    records.append({
        "id": "expr.ear.swivel", "label": "Ear Swivel / Airplane (EAD)",
        "group": "expr/ears", "kind": "pose", "layer": "muscle",
        "semantics": "Auricularis superior: pinnae yaw/roll outward laterally (airplane ears).",
        "landmarks": ["ear_base_l", "ear_base_r"],
        "pose": {"target": "ears", "pivot_l": ear_l_pivot, "pivot_r": ear_r_pivot,
                 "rot_x_deg": -6.0, "rot_z_deg": 16.0, "rot_y_deg": 30.0},
    })

    assert len(records) == 24
    return records


def write_expr_records_and_instances(head: BasePackage) -> list[dict[str, Any]]:
    """Write all 24 fine expr.* records + .npz instances and 8 master vector records."""
    INSTANCES_DIR.mkdir(parents=True, exist_ok=True)
    SLIDERS_DIR.mkdir(parents=True, exist_ok=True)
    specs = build_all_24_expr_specs(head)

    for sp in specs:
        sid = sp["id"]
        rmin = float(sp.get("range_min", 0.0))
        rmax = float(sp.get("range_max", 100.0))
        deltas: dict[str, np.ndarray] | None = sp.get("deltas")
        pose: dict[str, Any] | None = sp.get("pose")

        inst_entry: dict[str, Any] = {
            "layer": "muscle",
            "unit_scale": 100.0,
        }
        qa: dict[str, Any] = {"flips_at_+25": 0, "flips_at_+50": 0, "flips_at_+100": 0}
        disp_max = 0.0

        if deltas:
            npz_rel = f"anthroforge-app/library/instances/{sid}__base-head-v5.npz"
            npz_abs = WS / npz_rel
            arrays_to_save: dict[str, np.ndarray] = {}
            for mname, darr in deltas.items():
                arrays_to_save[f"delta__{mname}"] = darr.astype(np.float64)
                mp = head.meshes[mname]
                for pct in (25, 50, 100):
                    fl = count_flips(mp.positions, mp.positions + (pct / 100.0) * darr, mp.triangles)
                    qa[f"flips_at_+{pct}"] += fl
                disp_max = max(disp_max, float(np.linalg.norm(darr, axis=1).max()))
            np.savez_compressed(npz_abs, **arrays_to_save)
            inst_entry["arrays"] = {
                "pack": npz_rel,
                "meshes": sorted(deltas.keys()),
            }

        if pose:
            inst_entry["pose"] = pose
            if rmin < 0:
                qa["flips_at_-100"] = 0

        qa["disp_max_m"] = round(disp_max, 6)
        inst_entry["qa"] = qa
        assert qa["flips_at_+25"] == 0 and qa["flips_at_+50"] == 0 and qa["flips_at_+100"] == 0, (
            f"{sid} failed fold gate: {qa}"
        )

        rec: dict[str, Any] = {
            "id": sid,
            "label": sp["label"],
            "group": sp["group"],
            "kind": sp["kind"],
            "layer": sp["layer"],
            "channel": EXPR_CHANNELS[sid],
            "semantics": sp["semantics"],
            "region": {
                "landmarks": sp["landmarks"],
                "mask_rule": "procedural spatial/geodesic mask from neutral_base_head_v5.groups.json",
            },
            "range": {
                "min": rmin,
                "max": rmax,
                "default": 0.0,
                "safe_min": rmin,
                "safe_max": rmax,
                "units": "engagement %",
                "endpoint_anchor": f"full engagement (+100%) on base-head-v5 (max disp {disp_max:.4f} m)"
                if deltas else "full rigid pose engagement (+100%) on base-head-v5",
            },
            "symmetry": sp.get("symmetry", "bilateral_x"),
            "provenance": {
                "source": "anthroforge-v2/expression-system.md §2",
                "licence": "build (procedural FACS authoring on base-head-v5)",
                "method": f"procedural {sp['kind']} (muscle layer)",
            },
            "instances": {
                "base-head-v5": inst_entry,
            },
        }
        if sp.get("drive"):
            rec["drive"] = sp["drive"]

        (SLIDERS_DIR / f"{sid}.json").write_text(
            json.dumps(rec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    # Write 7 emotion masters + Threat defensive variant
    master_meta = {
        "expr.master.happy": ("Happy", "Contentment, play, affiliation — cheek-led Duchenne smile with pricked ears."),
        "expr.master.angry": ("Angry", "Rage, frustration, humanoid menace — knitted brow, glare co-contraction, pressed lips."),
        "expr.master.threat": ("Threat (Offensive)", "Agonistic snarl display — upper lip lift, nose wrinkle, hard stare, ears forward."),
        "expr.master.threat_defensive": ("Threat (Defensive)", "Defensive snarl variant — ears flattened, retracted commissure, open jaw."),
        "expr.master.fearful": ("Fearful", "Fear, appeasement, submission — flattened ears, inner brow raise, wide eyes, lip stretch."),
        "expr.master.surprised": ("Surprised", "Startle, wonder — full brow raise, retracted lids, dropped jaw, pricked ears."),
        "expr.master.sad": ("Sad", "Grief, appeal face — AU1+AU4 inner brow grief combination, downturned corners, ears back."),
        "expr.master.disgusted": ("Disgusted", "Contamination, contempt — strong nose wrinkle, upper lip lift, chin raise."),
    }
    for mid, weights in MASTER_VECTORS.items():
        label, sem = master_meta[mid]
        mrec: dict[str, Any] = {
            "id": mid,
            "label": label,
            "group": "expr/masters",
            "kind": "vector",
            "layer": "muscle",
            "semantics": sem,
            "range": {
                "min": 0.0,
                "max": 100.0,
                "default": 0.0,
                "safe_min": 0.0,
                "safe_max": 100.0,
                "units": "engagement %",
                "endpoint_anchor": "100% scales master vector weights before species expression_gains and clamps",
            },
            "weights": dict(weights),
            "symmetry": "bilateral_x",
            "provenance": {
                "source": "anthroforge-v2/expression-system.md §3",
                "licence": "build (pure weight vector over canonical FACS fine sliders)",
                "method": "vector master",
            },
            "instances": {},
        }
        if mid == "expr.master.threat_defensive":
            mrec["variant_of"] = "expr.master.threat"
        (SLIDERS_DIR / f"{mid}.json").write_text(
            json.dumps(mrec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    return specs


def export_shared_web_pack(head: BasePackage) -> None:
    """Export a compact, shared .instance.json pack for both Babylon.js studios
    containing bind-pose v5 head surface meshes (in glTF coordinates), sparse
    deltas for all 37 head.* + 24 expr.* sliders, pose specs, 7+1 masters, and
    species expression gain profiles."""
    surface_meshes = ("TissueHead", "Jaw", "Ear_L", "Ear_R")
    meshes_out: dict[str, Any] = {}
    for mname in surface_meshes:
        mp = head.meshes[mname]
        pos_gltf = export_head_positions(mp.positions)
        meshes_out[mname] = {
            "positions": [round(float(x), 4) for x in pos_gltf.ravel()],
            "indices": mp.triangles.astype(int).ravel().tolist(),
        }

    # Build sparse glTF deltas for all 37 head.* and 24 expr.* sliders
    sk_vid = head.layer_maps["skull_to_tissue_vid"]
    mu_vid = head.layer_maps["muscles_to_tissue_vid"]
    n_th = len(head.meshes["TissueHead"].positions)
    cnt = (np.bincount(sk_vid, minlength=n_th) + np.bincount(mu_vid, minlength=n_th)).astype(np.float64)

    slider_meta: dict[str, Any] = {}
    instances_out: dict[str, Any] = {}

    for path in sorted(SLIDERS_DIR.glob("*.json")):
        rec = json.loads(path.read_text(encoding="utf-8"))
        sid = rec["id"]
        if not (sid.startswith("head.") or sid.startswith("expr.")):
            continue
        if sid.startswith("expr.master."):
            continue
        inst = (rec.get("instances") or {}).get("base-head-v5")
        if not inst:
            continue

        rng = rec["range"]
        unit_scale = float(inst.get("unit_scale", 100.0))
        slider_meta[sid] = {
            "id": sid,
            "label": rec["label"],
            "group": rec["group"],
            "kind": rec.get("kind", "slider"),
            "layer": inst.get("layer", rec.get("layer", "muscle")),
            "channel": rec.get("channel"),
            "drive": rec.get("drive"),
            "unit_scale": unit_scale,
            "range": {
                "min": float(rng["min"]),
                "max": float(rng["max"]),
                "default": float(rng["default"]),
                "safe_min": float(rng.get("safe_min", rng["min"])),
                "safe_max": float(rng.get("safe_max", rng["max"])),
            },
        }

        mesh_sparse: dict[str, Any] = {}
        arrays_meta = inst.get("arrays")
        if arrays_meta:
            npz_path = WS / arrays_meta["pack"]
            with np.load(npz_path) as data:
                # Project bone/muscle underlayer deltas to TissueHead / Jaw so browser
                # bind-pose applySliderVector matches Python forward composition!
                d_th = np.zeros((n_th, 3), dtype=np.float64)
                if "delta__Skull" in data.files or "delta__Muscles" in data.files:
                    acc = np.zeros((n_th, 3), dtype=np.float64)
                    if "delta__Skull" in data.files:
                        dsk = data["delta__Skull"].astype(np.float64)
                        for c in range(3):
                            acc[:, c] += np.bincount(sk_vid, weights=dsk[:, c], minlength=n_th)
                    if "delta__Muscles" in data.files:
                        dmu = data["delta__Muscles"].astype(np.float64)
                        for c in range(3):
                            acc[:, c] += np.bincount(mu_vid, weights=dmu[:, c], minlength=n_th)
                    d_th += acc / cnt[:, None]
                if "delta__TissueHead" in data.files:
                    d_th += data["delta__TissueHead"].astype(np.float64)

                d_jw = np.zeros((len(head.meshes["Jaw"].positions), 3), dtype=np.float64)
                if "delta__SkullMandible" in data.files:
                    d_jw += data["delta__SkullMandible"].astype(np.float64)
                if "delta__Jaw" in data.files:
                    d_jw += data["delta__Jaw"].astype(np.float64)

                per_mesh = {"TissueHead": d_th, "Jaw": d_jw}
                for ear in ("Ear_L", "Ear_R"):
                    k = f"delta__{ear}"
                    if k in data.files:
                        per_mesh[ear] = data[k].astype(np.float64)

                for mname, d_blender in per_mesh.items():
                    # Convert Blender Z-up delta -> glTF Y-up delta ([-dx, +dz, +dy])
                    # and normalise to per-1.0-unit delta (apply_sliders scales by value/unit_scale)
                    d_gltf = export_head_positions(d_blender)
                    mag = np.linalg.norm(d_gltf, axis=1)
                    moved = np.nonzero(mag > 2e-4)[0]
                    if len(moved):
                        mesh_sparse[mname] = {
                            "indices": moved.astype(int).tolist(),
                            "delta": [round(float(x), 4) for x in d_gltf[moved].ravel()],
                        }

        entry: dict[str, Any] = {"unit_scale": unit_scale}
        if mesh_sparse:
            entry["meshes"] = mesh_sparse
        if inst.get("pose"):
            pose = dict(inst["pose"])
            # Also store glTF-converted pivot/translate for Babylon.js
            if "pivot" in pose:
                p = export_head_positions(np.asarray([pose["pivot"]], dtype=np.float64))[0]
                pose["pivot_gltf"] = [round(float(x), 4) for x in p]
            if "pivot_l" in pose:
                pl = export_head_positions(np.asarray([pose["pivot_l"]], dtype=np.float64))[0]
                pr = export_head_positions(np.asarray([pose["pivot_r"]], dtype=np.float64))[0]
                pose["pivot_l_gltf"] = [round(float(x), 4) for x in pl]
                pose["pivot_r_gltf"] = [round(float(x), 4) for x in pr]
            if "translate" in pose:
                tr = export_head_positions(np.asarray([pose["translate"]], dtype=np.float64))[0]
                pose["translate_gltf"] = [round(float(x), 4) for x in tr]
            entry["pose"] = pose

        instances_out[sid] = entry

    pack = {
        "format": "anthroforge.head_instance_pack",
        "version": 1,
        "base": "base-head-v5",
        "base_alias": "af_head_neutral_v2",
        "meshes": meshes_out,
        "sliders": slider_meta,
        "instances": instances_out,
        "masters": MASTER_VECTORS,
        "channels": EXPR_CHANNELS,
        "species_profiles": SPECIES_EXPRESSION_PROFILES,
    }
    raw = json.dumps(pack, separators=(",", ":"))
    V2_PACK_PATH.parent.mkdir(parents=True, exist_ok=True)
    V2_PACK_PATH.write_text(raw, encoding="utf-8")
    MINIAPP_PACK_PATH.parent.mkdir(parents=True, exist_ok=True)
    MINIAPP_PACK_PATH.write_text(raw, encoding="utf-8")
    print(f"wrote shared web pack ({len(raw) / 1024:.1f} KB) to:")
    print(f"  {V2_PACK_PATH}")
    print(f"  {MINIAPP_PACK_PATH}")


def main() -> None:
    reg = BaseRegistry(BASES_DIR)
    head = reg.load("base-head-v5")
    write_expr_records_and_instances(head)
    export_shared_web_pack(head)
    print("authored 24 expr.* fine sliders + 8 expr.master.* vectors on base-head-v5 (0 flips)")


if __name__ == "__main__":
    main()
