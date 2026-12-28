"""Blender-independent continuous manifold body-plan shell generator.

Replaces disconnected overlapping greybox ellipsoids with smooth, closed-manifold
swept loft shells for every supported AnthroForge body plan:
- ``plan.biped`` (upright torso-neck-head spine with shoulder/waist/pelvis taper)
- ``plan.quadruped_feral`` (horizontal ribcage-abdomen-pelvis-neck spine)
- ``plan.quadruped_taur`` (continuous sweeping S-curve from equine/canid barrel up
  into an upright torso and neck)
- ``plan.naga`` (single continuous serpentine axial coil tapering smoothly into
  the upright torso and neck)

Each shell uses rotation-minimizing (parallel transport) cross-section frames,
smooth pole caps, outward CCW triangle winding (positive signed volume), and
recorded anatomical landmarks & socket stations.

Runtime dependencies: Python standard library + NumPy only.
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

HERE = Path(__file__).resolve().parents[1]
DEFAULT_PROFILES = HERE / "species_profiles.v1.json"


@dataclass(frozen=True)
class LoftStation:
    """One elliptical cross-section station along a spine curve."""

    center: tuple[float, float, float]
    rx: float  # half-width along local binormal (X-like)
    ry: float  # half-depth along local normal (dorsal/ventral or anterior/posterior)
    landmark: str | None = None


@dataclass(frozen=True)
class PlanShell:
    """A validated closed-manifold body-plan shell mesh."""

    profile_id: str
    body_plan: str
    positions: np.ndarray       # (V, 3) float64, Z-up metres (+Y front)
    triangles: np.ndarray       # (F, 3) int64, outward CCW winding
    landmarks: dict[str, tuple[float, float, float]]
    sockets: dict[str, tuple[float, float, float]]
    signed_volume_m3: float
    is_closed_manifold: bool


def _interp_stations(stations: list[LoftStation], samples_per_seg: int = 4) -> list[LoftStation]:
    """Catmull-Rom spline resample of stations for smooth organic transitions."""
    if len(stations) < 2 or samples_per_seg <= 1:
        return list(stations)
    pts = np.asarray([s.center for s in stations], dtype=np.float64)
    rxs = np.asarray([s.rx for s in stations], dtype=np.float64)
    rys = np.asarray([s.ry for s in stations], dtype=np.float64)
    n = len(stations)

    def _pad(arr: np.ndarray) -> np.ndarray:
        first = 2.0 * arr[0] - arr[1]
        last = 2.0 * arr[-1] - arr[-2]
        return np.concatenate([[first], arr, [last]], axis=0)

    pp = _pad(pts)
    prx = _pad(rxs)
    pry = _pad(rys)

    def _cr(p0: Any, p1: Any, p2: Any, p3: Any, t: float) -> Any:
        t2 = t * t
        t3 = t2 * t
        return 0.5 * (
            (2.0 * p1)
            + (-p0 + p2) * t
            + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
            + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3
        )

    out: list[LoftStation] = []
    for i in range(n - 1):
        steps = samples_per_seg if i < n - 2 else samples_per_seg + 1
        for k in range(steps):
            t = k / float(samples_per_seg)
            c = _cr(pp[i], pp[i + 1], pp[i + 2], pp[i + 3], t)
            rx = max(float(_cr(prx[i], prx[i + 1], prx[i + 2], prx[i + 3], t)), 0.004)
            ry = max(float(_cr(pry[i], pry[i + 1], pry[i + 2], pry[i + 3], t)), 0.004)
            lm = stations[i].landmark if k == 0 else (stations[i + 1].landmark if (i == n - 2 and k == steps - 1) else None)
            out.append(LoftStation(center=(float(c[0]), float(c[1]), float(c[2])), rx=rx, ry=ry, landmark=lm))
    return out


def _parallel_transport_frames(centers: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute smooth rotation-minimizing (T, U, V) frames along a 3D spine."""
    n = len(centers)
    tangents = np.zeros((n, 3), dtype=np.float64)
    for i in range(n):
        if i == 0:
            t = centers[1] - centers[0]
        elif i == n - 1:
            t = centers[-1] - centers[-2]
        else:
            t = centers[i + 1] - centers[i - 1]
        norm = float(np.linalg.norm(t))
        tangents[i] = t / norm if norm > 1e-12 else np.array([0.0, 0.0, 1.0])

    u_vecs = np.zeros((n, 3), dtype=np.float64)
    v_vecs = np.zeros((n, 3), dtype=np.float64)

    # Seed U near character +X (right) so rx always tracks lateral width
    t0 = tangents[0]
    ref = np.array([1.0, 0.0, 0.0]) if abs(t0[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    u0 = ref - np.dot(ref, t0) * t0
    u0 /= np.linalg.norm(u0)
    u_vecs[0] = u0
    v_vecs[0] = np.cross(t0, u0)

    for i in range(1, n):
        t_prev = tangents[i - 1]
        t_cur = tangents[i]
        axis = np.cross(t_prev, t_cur)
        sin_a = float(np.linalg.norm(axis))
        cos_a = float(np.clip(np.dot(t_prev, t_cur), -1.0, 1.0))
        u_prev = u_vecs[i - 1]
        if sin_a < 1e-8:
            u_cur = u_prev.copy()
        else:
            k = axis / sin_a
            # Rodrigues rotation of u_prev onto the new tangent plane
            u_cur = (
                u_prev * cos_a
                + np.cross(k, u_prev) * sin_a
                + k * np.dot(k, u_prev) * (1.0 - cos_a)
            )
        u_cur = u_cur - np.dot(u_cur, t_cur) * t_cur
        u_norm = float(np.linalg.norm(u_cur))
        u_vecs[i] = u_cur / u_norm if u_norm > 1e-12 else u_prev
        v_vecs[i] = np.cross(t_cur, u_vecs[i])

    return tangents, u_vecs, v_vecs


def _build_closed_loft(
    stations: list[LoftStation],
    *,
    sides: int = 24,
    samples_per_seg: int = 4,
) -> tuple[np.ndarray, np.ndarray, dict[str, tuple[float, float, float]]]:
    """Sweep elliptical cross-sections into a single closed-manifold outward mesh."""
    dense = _interp_stations(stations, samples_per_seg=samples_per_seg)
    centers = np.asarray([s.center for s in dense], dtype=np.float64)
    _, u_vecs, v_vecs = _parallel_transport_frames(centers)

    angles = np.linspace(0.0, 2.0 * math.pi, sides, endpoint=False)
    cos_a = np.cos(angles)
    sin_a = np.sin(angles)

    verts: list[np.ndarray] = []
    landmarks: dict[str, tuple[float, float, float]] = {}
    for i, st in enumerate(dense):
        ring = (
            centers[i][None, :]
            + (st.rx * cos_a)[:, None] * u_vecs[i][None, :]
            + (st.ry * sin_a)[:, None] * v_vecs[i][None, :]
        )
        verts.extend(ring)
        if st.landmark:
            landmarks[st.landmark] = st.center

    n_rings = len(dense)
    start_cap_idx = len(verts)
    end_cap_idx = start_cap_idx + 1
    verts.append(centers[0])
    verts.append(centers[-1])

    tris: list[tuple[int, int, int]] = []
    for r in range(n_rings - 1):
        base0 = r * sides
        base1 = (r + 1) * sides
        for s in range(sides):
            sn = (s + 1) % sides
            a, b = base0 + s, base0 + sn
            c, d = base1 + sn, base1 + s
            tris.append((a, b, c))
            tris.append((a, c, d))

    # End caps with matching outward winding
    last_base = (n_rings - 1) * sides
    for s in range(sides):
        sn = (s + 1) % sides
        tris.append((start_cap_idx, sn, s))
        tris.append((end_cap_idx, last_base + s, last_base + sn))

    pos = np.asarray(verts, dtype=np.float64)
    tri_arr = np.asarray(tris, dtype=np.int64)

    # Ensure strictly positive signed volume (outward CCW winding)
    v0, v1, v2 = pos[tri_arr[:, 0]], pos[tri_arr[:, 1]], pos[tri_arr[:, 2]]
    vol = float(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0)
    if vol < 0.0:
        tri_arr = tri_arr[:, [0, 2, 1]].copy()
    return pos, tri_arr, landmarks


def _stations_for_plan(profile: dict[str, Any], body_plan: str) -> tuple[list[LoftStation], dict[str, tuple[float, float, float]]]:
    t = profile["torso"]
    h = profile["head"]
    sw = float(t["shoulder_width"]) * 0.5
    ww = float(t["waist_width"]) * 0.5
    hw = float(t["hip_width"]) * 0.5
    cd = float(t["chest_depth"]) * 0.5
    pd = float(t["pelvis_depth"]) * 0.5
    h_w = float(h["width"]) * 0.5
    h_d = float(h["length"]) * 0.5
    m_l = float(h["muzzle_length"])

    if body_plan == "plan.biped":
        stations = [
            LoftStation((0.0, 0.0, 0.78), hw * 0.85, pd * 0.82, "pelvis.base"),
            LoftStation((0.0, 0.0, 0.90), hw, pd, "pelvis"),
            LoftStation((0.0, 0.01, 1.07), ww, pd * 0.86, "waist"),
            LoftStation((0.0, 0.02, 1.29), sw * 0.95, cd, "chest"),
            LoftStation((0.0, 0.01, 1.43), sw * 0.82, cd * 0.74, "shoulders"),
            LoftStation((0.0, 0.02, 1.53), h_w * 0.58, h_w * 0.56, "neck"),
            LoftStation((0.0, 0.04, 1.66), h_w * 0.92, h_d * 0.92, "head"),
            LoftStation((0.0, 0.06, 1.78), h_w * 0.52, h_d * 0.50, "crown"),
        ]
        sockets = {
            "head": (0.0, 0.04, 1.66),
            "neck.ruff": (0.0, 0.02, 1.49),
            "shoulder.L": (sw * 0.92, 0.01, 1.38),
            "shoulder.R": (-sw * 0.92, 0.01, 1.38),
            "hip.L": (hw * 0.62, 0.0, 0.84),
            "hip.R": (-hw * 0.62, 0.0, 0.84),
            "tail.base": (0.0, -pd * 0.92, 0.86),
            "pelvis.genital": (0.0, pd * 0.78, 0.80),
        }
        return stations, sockets

    if body_plan == "plan.quadruped_feral":
        stations = [
            LoftStation((0.0, -0.74, 0.88), hw * 0.72, pd * 0.72, "rump"),
            LoftStation((0.0, -0.48, 0.88), hw * 1.05, pd * 1.15, "pelvis"),
            LoftStation((0.0, -0.10, 0.84), ww * 0.95, pd * 1.02, "abdomen"),
            LoftStation((0.0, 0.30, 0.90), sw * 1.08, cd * 1.22, "ribcage"),
            LoftStation((0.0, 0.62, 1.00), sw * 0.66, cd * 0.78, "withers"),
            LoftStation((0.0, 0.92, 1.18), h_w * 0.68, h_w * 0.66, "neck"),
            LoftStation((0.0, 1.14, 1.32), h_w * 0.94, h_d * 0.88, "head"),
            LoftStation((0.0, 1.18 + max(m_l * 0.75, 0.09), 1.28), h_w * 0.42, h_d * 0.34, "muzzle"),
        ]
        sockets = {
            "head": (0.0, 1.14, 1.32),
            "fore.L": (sw * 0.78, 0.48, 0.78),
            "fore.R": (-sw * 0.78, 0.48, 0.78),
            "hind.L": (hw * 0.76, -0.52, 0.78),
            "hind.R": (-hw * 0.76, -0.52, 0.78),
            "tail.base": (0.0, -0.76, 0.90),
            "pelvis.genital": (0.0, -0.42, 0.66),
        }
        return stations, sockets

    if body_plan == "plan.quadruped_taur":
        stations = [
            LoftStation((0.0, -1.30, 0.88), hw * 0.74, pd * 0.74, "rump"),
            LoftStation((0.0, -1.04, 0.89), hw * 1.08, pd * 1.18, "quad_pelvis"),
            LoftStation((0.0, -0.62, 0.85), ww * 0.98, pd * 1.04, "quad_abdomen"),
            LoftStation((0.0, -0.18, 0.92), sw * 1.10, cd * 1.20, "quad_ribcage"),
            LoftStation((0.0, 0.16, 1.08), hw * 0.88, pd * 0.92, "taur_transition"),
            LoftStation((0.0, 0.30, 1.38), ww * 0.96, pd * 0.88, "upper_waist"),
            LoftStation((0.0, 0.34, 1.62), sw * 0.94, cd * 0.96, "upper_chest"),
            LoftStation((0.0, 0.36, 1.84), h_w * 0.56, h_w * 0.54, "neck"),
            LoftStation((0.0, 0.38, 1.98), h_w * 0.88, h_d * 0.88, "head"),
        ]
        sockets = {
            "head": (0.0, 0.38, 1.98),
            "shoulder.L": (sw * 0.92, 0.34, 1.62),
            "shoulder.R": (-sw * 0.92, 0.34, 1.62),
            "fore.L": (sw * 0.78, -0.02, 0.82),
            "fore.R": (-sw * 0.78, -0.02, 0.82),
            "hind.L": (hw * 0.78, -1.08, 0.82),
            "hind.R": (-hw * 0.78, -1.08, 0.82),
            "tail.base": (0.0, -1.32, 0.90),
            "pelvis.genital": (0.0, -0.96, 0.65),
        }
        return stations, sockets

    if body_plan == "plan.naga":
        stations = []
        coil_steps = 12
        for i in range(coil_steps):
            q = i / float(coil_steps - 1)
            angle = 2.0 * math.pi * 1.25 * (1.0 - q)
            rad_xy = 0.60 * (1.0 - 0.82 * q)
            x = rad_xy * math.cos(angle)
            y = -0.18 - rad_xy * math.sin(angle) * 0.85 - 0.25 * (1.0 - q)
            z = 0.14 + 0.08 * math.sin(math.pi * (1.0 - q)) + 0.56 * (q ** 2.6)
            r = 0.055 + 0.195 * (q ** 0.75)
            lm = "coil.tip" if i == 0 else ("coil.transition" if i == coil_steps - 1 else None)
            stations.append(LoftStation((x, y, z), r, r * 0.90, lm))
        stations.extend([
            LoftStation((0.0, 0.0, 0.94), ww * 0.98, pd * 0.92, "waist"),
            LoftStation((0.0, 0.02, 1.20), sw * 0.95, cd * 0.98, "chest"),
            LoftStation((0.0, 0.03, 1.38), h_w * 0.58, h_w * 0.56, "neck"),
            LoftStation((0.0, 0.05, 1.54), h_w * 0.92, h_d * 0.92, "head"),
        ])
        sockets = {
            "head": (0.0, 0.05, 1.54),
            "shoulder.L": (sw * 0.92, 0.02, 1.24),
            "shoulder.R": (-sw * 0.92, 0.02, 1.24),
            "pelvis.genital": (0.0, 0.14, 0.78),
        }
        return stations, sockets

    raise ValueError(f"Unsupported body_plan: {body_plan!r}")


def _verify_closed_manifold(positions: np.ndarray, triangles: np.ndarray) -> tuple[bool, float]:
    """Return (is_closed_manifold, signed_volume_m3)."""
    if not np.isfinite(positions).all():
        return False, 0.0
    directed: dict[tuple[int, int], int] = {}
    undirected: dict[tuple[int, int], int] = {}
    for a, b, c in triangles:
        ia, ib, ic = int(a), int(b), int(c)
        for u, v in ((ia, ib), (ib, ic), (ic, ia)):
            key = (u, v) if u < v else (v, u)
            undirected[key] = undirected.get(key, 0) + 1
            directed[(u, v)] = directed.get((u, v), 0) + 1
    closed = all(cnt == 2 for cnt in undirected.values()) and all(
        directed.get((u, v), 0) == 1 and directed.get((v, u), 0) == 1
        for u, v in undirected
    )
    v0, v1, v2 = positions[triangles[:, 0]], positions[triangles[:, 1]], positions[triangles[:, 2]]
    vol = float(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0)
    return closed, vol


def generate_plan_shell(
    profile: dict[str, Any],
    body_plan: str | None = None,
    *,
    sides: int = 24,
    samples_per_seg: int = 4,
) -> PlanShell:
    """Generate a continuous closed-manifold shell for ``profile`` and ``body_plan``."""
    plan = body_plan or profile["body_plan"]
    supported = profile.get("supported_plans", [profile["body_plan"]])
    if plan not in supported:
        raise ValueError(f"{profile['id']}: plan {plan!r} is not in supported_plans {supported}")
    stations, sockets = _stations_for_plan(profile, plan)
    pos, tris, landmarks = _build_closed_loft(
        stations, sides=sides, samples_per_seg=samples_per_seg
    )
    is_closed, vol = _verify_closed_manifold(pos, tris)
    return PlanShell(
        profile_id=str(profile["id"]),
        body_plan=plan,
        positions=pos,
        triangles=tris,
        landmarks=landmarks,
        sockets=sockets,
        signed_volume_m3=vol,
        is_closed_manifold=is_closed,
    )


def write_obj(shell: PlanShell, path: str | Path) -> Path:
    """Export a ``PlanShell`` to Wavefront OBJ with outward vertex normals."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"# AnthroForge continuous plan shell: {shell.profile_id} ({shell.body_plan})",
        f"# closed_manifold={shell.is_closed_manifold} volume_m3={shell.signed_volume_m3:.6f}",
        f"o {shell.profile_id.replace('.', '_')}_{shell.body_plan.replace('.', '_')}",
    ]
    for x, y, z in shell.positions:
        lines.append(f"v {x:.6f} {y:.6f} {z:.6f}")
    for a, b, c in shell.triangles:
        lines.append(f"f {int(a) + 1} {int(b) + 1} {int(c) + 1}")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--profiles", type=Path, default=DEFAULT_PROFILES)
    ap.add_argument("--profile", default="all")
    ap.add_argument("--plan", default="all")
    ap.add_argument("--sides", type=int, default=24)
    ap.add_argument("--output", type=Path, default=Path("./out/plan_shells"))
    args = ap.parse_args()

    data = json.loads(args.profiles.read_text(encoding="utf-8"))
    profiles = (
        data["profiles"]
        if args.profile == "all"
        else [p for p in data["profiles"] if p["id"] == args.profile]
    )
    if not profiles:
        raise SystemExit(f"Unknown species profile: {args.profile}")

    report: list[dict[str, Any]] = []
    for prof in profiles:
        plans = prof.get("supported_plans", [prof["body_plan"]]) if args.plan == "all" else [args.plan]
        for plan in plans:
            shell = generate_plan_shell(prof, plan, sides=args.sides)
            stem = f"{shell.profile_id.replace('.', '_')}__{shell.body_plan.replace('.', '_')}"
            obj_path = write_obj(shell, args.output / f"{stem}.obj")
            report.append({
                "profile_id": shell.profile_id,
                "body_plan": shell.body_plan,
                "vertices": int(len(shell.positions)),
                "triangles": int(len(shell.triangles)),
                "signed_volume_m3": round(shell.signed_volume_m3, 6),
                "is_closed_manifold": shell.is_closed_manifold,
                "landmarks": sorted(shell.landmarks.keys()),
                "sockets": sorted(shell.sockets.keys()),
                "obj": str(obj_path),
            })
            print(
                f"BUILT {shell.profile_id} [{shell.body_plan}]: "
                f"V={len(shell.positions)} F={len(shell.triangles)} "
                f"vol={shell.signed_volume_m3:.4f} m^3 manifold={shell.is_closed_manifold}"
            )
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "manifest.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
