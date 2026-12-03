#!/usr/bin/env python3
"""Neutral Base Head v6 build: full facial topology & mouth occlusion canon.

Implements all six facial topology canons from model-craft/b12-face/FACE_CRAFT.md
plus clean rest and jaw-open dental/lingual occlusion on the v4 head geometry:
 1. Buccal commissure sculpt + LipCage (F-M7/F-M8) with commissure poles near
    (+-0.165, 0.08, -0.18) and post-pinch margin & dental separation (0 overlaps
    on unfiltered LipCage triangles at 0/-10/-20/-30 deg).
 2. Recessed NoseSeat groove in TissueHead + NoseLeather with two open recessed
    nostril pocket loops + continuous Philtrum crease to LipCage (F-M4..F-M6).
 3. Temple-to-temple Stop break-line loop (F-M1) + dense mystacial WhiskerPad
    quad patches with follicle anchor vertex groups (F-M10).
 4. Four-loop concentric orbital sockets in TissueHead (0 buried eyeball verts)
    + coupled Eyeball/Iris/Pupil/Eyelid/LidMargin seat & yaw at Interorbital = 0.19,
    with open-margin Eyelid (>=5 radial quad rows) & LidMargin (>=4 radial quad rows)
    shells (F-E1..F-E5).
 5. Two-sided solidified cartilage Ear_L/Ear_R grids with positive thickness,
    0 interior edge folds < 0.01, and 5 anatomical vertex groups:
    EarBaseCrease, EarConcha, EarAntihelix, EarScapha, EarTip (F-A1..F-A5).
 6. Seated TeethUpper, TeethLower, and Tongue with positive rest/open clearance
    (0 overlaps at 0/-10/-20/-30 deg), Tongue & SkullMandible origins at jaw hinge
    (0, -0.2167, -0.1249), and 0 stale body/limb vertex groups on Tongue.
 7. Untouched NeckSocket & NeckSocketDisc boundaries; .blend-only Skull,
    SkullMandible, and Muscles reference layers excluded from .glb export.

Run:
    PYTHONDONTWRITEBYTECODE=1 HOME=/tmp/af_home xvfb-run -a blender -b --threads 2 \
        --python anthroforge-v2/base-head-v6/work/build_v6.py
"""
from collections import Counter, defaultdict, deque
import heapq
import json
import math
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
REPO = OUT.parent.parent
V4_GLB = REPO / "anthroforge-v2" / "base-head-v4" / "neutral_base_head_v4.glb"
WORK = OUT / "work"
RENDERS = OUT / "renders"
WORK.mkdir(parents=True, exist_ok=True)
RENDERS.mkdir(parents=True, exist_ok=True)

LOG = {}
HINGE = np.array([0.0, -0.2167, -0.1249], dtype=float)
LOG["hinge"] = [round(float(v), 4) for v in HINGE]


def sstep(x, a, b):
    t = np.clip((np.asarray(x, float) - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def resample_curve(P, n_pts):
    d = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))])
    s = np.linspace(0.0, d[-1], n_pts)
    return np.stack([np.interp(s, d, P[:, k]) for k in range(3)], axis=1), float(d[-1])


def tris_from_polys(faces):
    tris = []
    for f in faces:
        for t in range(1, len(f) - 1):
            tris.append((int(f[0]), int(f[t]), int(f[t + 1])))
    return tris


def make_bvh(pts, faces):
    tris = tris_from_polys(faces)
    return BVHTree.FromPolygons([Vector(tuple(p)) for p in pts], tris, all_triangles=True)


def ensure_material(name, rgba, roughness=0.55):
    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name=name)
        mat.use_nodes = True
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        if bsdf is not None:
            bsdf.inputs["Base Color"].default_value = rgba
            bsdf.inputs["Roughness"].default_value = roughness
    return mat


def swap_mesh(obj, verts, faces, mat_name=None):
    old = obj.data
    mats = list(old.materials) if old is not None else []
    me = bpy.data.meshes.new(obj.name + "_v6")
    me.from_pydata([tuple(map(float, v)) for v in verts], [], [tuple(map(int, f)) for f in faces])
    me.update()
    if mat_name is not None:
        me.materials.append(bpy.data.materials[mat_name])
    else:
        for m in mats:
            me.materials.append(m)
    obj.data = me
    if old is not None and old.users == 0:
        bpy.data.meshes.remove(old)


# ==============================================================================
# 1. Clean import of neutral_base_head_v4.glb & weld hard-edge split vertices
# ==============================================================================
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=str(V4_GLB))

for o in list(bpy.data.objects):
    if o.type != "MESH":
        bpy.data.objects.remove(o, do_unlink=True)
        continue
    o.rotation_mode = "XYZ"
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6)
    bm.to_mesh(o.data)
    bm.free()
    o.data.update()

O = {o.name: o for o in bpy.data.objects if o.type == "MESH"}
ensure_material("Bone", (0.85, 0.82, 0.75, 1.0), 0.45)
ensure_material("Muscle", (0.58, 0.22, 0.20, 1.0), 0.55)

for ref_name, loc, mat_nm in (
    ("Skull", (0.0, 0.0, 0.0), "Bone"),
    ("Muscles", (0.0, 0.0, 0.0), "Muscle"),
    ("SkullMandible", tuple(HINGE), "Bone"),
):
    me = bpy.data.meshes.new(ref_name + "_init")
    me.materials.append(bpy.data.materials[mat_nm])
    ob = bpy.data.objects.new(ref_name, me)
    ob.location = Vector(loc)
    bpy.context.scene.collection.objects.link(ob)
    O[ref_name] = ob

bpy.context.view_layer.update()

# Record untouched NeckSocket / NeckSocketDisc checksums
for ns_name in ("NeckSocket", "NeckSocketDisc"):
    ns_v = np.array([tuple(v.co) for v in O[ns_name].data.vertices], float)
    LOG[ns_name + "_verts"] = len(ns_v)
    LOG[ns_name + "_sum"] = [round(float(x), 6) for x in ns_v.sum(axis=0)]


# ==============================================================================
# 2. Dental & Tongue Seating + Jaw Hinge Pivot (Req 7 & Req 8)
#    Done BEFORE LipCage so LipCage dental clearance uses seated arcades!
# ==============================================================================
TU_OBJ = O["TeethUpper"]
TL_OBJ = O["TeethLower"]
TG_OBJ = O["Tongue"]

# Keep TeethUpper untouched (preserves pal_z = -0.1799 & 2x 20-vert canine islands)
tu_w = np.array([tuple(TU_OBJ.matrix_world @ v.co) for v in TU_OBJ.data.vertices], float)
tu_f = [tuple(p.vertices) for p in TU_OBJ.data.polygons]
bvh_tu = make_bvh(tu_w, tu_f)

# Seat TeethLower downward for positive rest occlusal clearance (0 overlaps at 0/-10/-20/-30)
tl_local = np.array([tuple(v.co) for v in TL_OBJ.data.vertices], float)
tl_w = tl_local + HINGE
tl_f = [tuple(p.vertices) for p in TL_OBJ.data.polygons]

# Smooth occlusal drop (-0.0085 L overall, slightly deeper at posterior split ridge)
post_trim = 0.0025 * (1.0 - sstep(tl_w[:, 1], -0.02, 0.12))
tl_w[:, 2] -= (0.0085 + post_trim)
# Iteratively nudge any remaining vertex within 0.0045 L of TeethUpper downward
for _ in range(4):
    for idx in range(len(tl_w)):
        loc, _, _, dist = bvh_tu.find_nearest(Vector(tuple(tl_w[idx])))
        if dist is not None and dist < 0.0045 and tl_w[idx, 2] > loc.z - 0.0055:
            tl_w[idx, 2] -= (0.0050 - float(dist))
TL_OBJ.location = Vector(HINGE)
TL_OBJ.data.vertices.foreach_set("co", (tl_w - HINGE).ravel())
TL_OBJ.data.update()
bpy.context.view_layer.update()
bvh_tl = make_bvh(tl_w, tl_f)

# Build clean seated Tongue inside the lingual U-arch & pivot at HINGE
# Wait: inspect existing Tongue topology (457v, 880f) — reshape cleanly into the lingual trough!
tg_orig = np.array([tuple(TG_OBJ.matrix_world @ v.co) for v in TG_OBJ.data.vertices], float)
tg_f = [tuple(p.vertices) for p in TG_OBJ.data.polygons]

# Map Tongue smoothly into the safe oral corridor between TeethLower floor & TeethUpper palate:
# y range: [-0.125, +0.262] (strictly > HINGE[1] = -0.2167 and behind lower incisors at y=0.285)
y_min0, y_max0 = float(tg_orig[:, 1].min()), float(tg_orig[:, 1].max())
u_y = (tg_orig[:, 1] - y_min0) / max(y_max0 - y_min0, 1e-9)  # 0 posterior -> 1 tip
tg_w = tg_orig.copy()
tg_w[:, 1] = -0.125 + u_y * (0.262 - (-0.125))

# Compute safe lingual half-width and floor/roof z along y from seated TeethLower & TeethUpper
y_stations = np.linspace(-0.13, 0.27, 25)
floor_s = np.zeros_like(y_stations)
roof_s = np.zeros_like(y_stations)
halfw_s = np.zeros_like(y_stations)
for k, ys in enumerate(y_stations):
    # TeethLower midline floor (|x| < 0.045)
    m_tl = tl_w[(np.abs(tl_w[:, 1] - ys) < 0.032) & (np.abs(tl_w[:, 0]) < 0.048)]
    floor_s[k] = float(m_tl[:, 2].max()) + 0.0065 if len(m_tl) else (-0.285 - 0.16 * max(0.0, ys))
    # TeethUpper roof (all x within |x| < 0.055)
    m_tu = tu_w[(np.abs(tu_w[:, 1] - ys) < 0.032) & (np.abs(tu_w[:, 0]) < 0.058)]
    roof_s[k] = float(m_tu[:, 2].min()) - 0.0075 if len(m_tu) else (-0.215 - 0.18 * max(0.0, ys))
    # Lingual inner tooth wall (lateral teeth with |x| > 0.040)
    lat_tl = tl_w[(np.abs(tl_w[:, 1] - ys) < 0.032) & (np.abs(tl_w[:, 0]) > 0.040)]
    lat_tu = tu_w[(np.abs(tu_w[:, 1] - ys) < 0.032) & (np.abs(tu_w[:, 0]) > 0.040)]
    w_lim = 0.046
    if len(lat_tl):
        w_lim = min(w_lim, float(np.abs(lat_tl[:, 0]).min()) - 0.0065)
    if len(lat_tu):
        w_lim = min(w_lim, float(np.abs(lat_tu[:, 0]).min()) - 0.0065)
    halfw_s[k] = max(0.018, w_lim)

# Smooth station curves
for arr in (floor_s, roof_s, halfw_s):
    arr[1:-1] = 0.25 * arr[:-2] + 0.50 * arr[1:-1] + 0.25 * arr[2:]

# Normalize each slice's x and z within original Tongue and remap into safe corridor
for i in range(len(tg_w)):
    yi = tg_w[i, 1]
    y0_orig = tg_orig[i, 1]
    band0 = tg_orig[np.abs(tg_orig[:, 1] - y0_orig) < 0.025]
    xmax0 = max(float(np.abs(band0[:, 0]).max()), 1e-4)
    zmin0, zmax0 = float(band0[:, 2].min()), float(band0[:, 2].max())
    uz = (tg_orig[i, 2] - zmin0) / max(zmax0 - zmin0, 1e-4)
    ux = tg_orig[i, 0] / xmax0  # in [-1, 1]

    hw = float(np.interp(yi, y_stations, halfw_s)) * (1.0 - 0.38 * sstep(u_y[i], 0.72, 1.0))
    z_lo = float(np.interp(yi, y_stations, floor_s))
    z_hi = float(np.interp(yi, y_stations, roof_s))
    if z_hi < z_lo + 0.010:
        midz = 0.5 * (z_lo + z_hi)
        z_lo, z_hi = midz - 0.005, midz + 0.005
    thick = min(0.024, 0.72 * (z_hi - z_lo)) * (1.0 - 0.42 * sstep(u_y[i], 0.75, 1.0))
    z_base = z_lo + 0.12 * (z_hi - z_lo)
    # Subtle dorsal midline sulcus
    sulcus = -0.0015 * (1.0 - ux * ux) * (1.0 - sstep(u_y[i], 0.85, 1.0))
    tg_w[i, 0] = ux * hw
    tg_w[i, 2] = z_base + uz * thick + sulcus

# Enforce strict symmetrisation on Tongue if mirror pairs exist, and pivot at HINGE
TG_OBJ.location = Vector(HINGE)
TG_OBJ.matrix_world = Matrix.Translation(Vector(HINGE))
TG_OBJ.data.vertices.foreach_set("co", (tg_w - HINGE).ravel())
TG_OBJ.data.update()
for vg in list(TG_OBJ.vertex_groups):
    TG_OBJ.vertex_groups.remove(vg)
bpy.context.view_layer.update()

bvh_tg = make_bvh(tg_w, tg_f)
LOG["dental_seating_precheck"] = {
    "tu_vs_tl_rest": len(bvh_tu.overlap(bvh_tl)),
    "tg_vs_tl_rest": len(bvh_tg.overlap(bvh_tl)),
    "tg_vs_tu_rest": len(bvh_tg.overlap(bvh_tu)),
}


# ==============================================================================
# 3. Merge TissueHead + Jaw, Sculpt Buccal Commissures & Build LipCage (Req 5)
# ==============================================================================
TIS = O["TissueHead"]
JAW = O["Jaw"]
JAW.location = Vector(HINGE)
bpy.context.view_layer.update()

tis_v0 = [tuple(v.co) for v in TIS.data.vertices]
jaw_v0 = [tuple(np.array(tuple(v.co)) + HINGE) for v in JAW.data.vertices]
tis_f0 = [tuple(p.vertices) for p in TIS.data.polygons]
jaw_f0 = [tuple(p.vertices) for p in JAW.data.polygons]

key2idx, verts = {}, []


def addv(c):
    k = (round(c[0], 6), round(c[1], 6), round(c[2], 6))
    if k not in key2idx:
        key2idx[k] = len(verts)
        verts.append(c)
    return key2idx[k]


remap_t = [addv(c) for c in tis_v0]
remap_j = [addv(c) for c in jaw_v0]
raw_faces = [tuple(remap_t[i] for i in f) for f in tis_f0] + [tuple(remap_j[i] for i in f) for f in jaw_f0]
raw_owner = ["T"] * len(tis_f0) + ["J"] * len(jaw_f0)
faces, face_owner = [], []
for f, o in zip(raw_faces, raw_owner):
    if len(set(f)) == len(f):
        faces.append(f)
        face_owner.append(o)
V = np.array(verts, float)
NV = len(V)

# Find T-J seam path before buccal sculpt
edge_faces0 = defaultdict(list)
for fi, f in enumerate(faces):
    for i in range(len(f)):
        a, b = f[i], f[(i + 1) % len(f)]
        edge_faces0[(min(a, b), max(a, b))].append(fi)
seam_edges = [e for e, fs in edge_faces0.items() if len(fs) == 2 and face_owner[fs[0]] != face_owner[fs[1]]]
s_adj = defaultdict(list)
for a, b in seam_edges:
    s_adj[a].append(b)
    s_adj[b].append(a)
ends = [i for i in s_adj if len(s_adj[i]) == 1]
loop = [ends[0]]
prev, cur = -1, ends[0]
while True:
    nxt = [w for w in s_adj[cur] if w != prev]
    if not nxt:
        break
    w = nxt[0]
    loop.append(w)
    prev, cur = cur, w
    if len(loop) > len(s_adj) + 2:
        break
assert len(loop) == len(s_adj), "Seam walk failed"

# Buccal commissure tuck on merged V:
# Smoothly tuck the lateral buccal pouch around y=0.08, z=-0.18 inward from |x|~0.2285
# to |x|=0.1650 while keeping y <= -0.02 (ZB/JawWidth) and y >= 0.235 (ycan=0.2908 MuzzleWidth)
# and z >= -0.105 (orbital socket) 100% untouched!
wy = sstep(V[:, 1], -0.025, 0.055) * (1.0 - sstep(V[:, 1], 0.115, 0.235))
wz = sstep(V[:, 2], -0.255, -0.200) * (1.0 - sstep(V[:, 2], -0.150, -0.105))
wx = sstep(np.abs(V[:, 0]), 0.135, 0.195)
w_buccal = wy * wz * wx

# Target |x| in buccal pocket: pull excess above 0.163 inward smoothly
excess_x = np.maximum(0.0, np.abs(V[:, 0]) - 0.1625)
V[:, 0] -= np.sign(V[:, 0]) * excess_x * 0.96 * w_buccal
# Slight downward settle (-0.008) so seam at y=0.08 passes cleanly through z=-0.180
V[:, 2] += (-0.180 - V[:, 2]) * 0.45 * w_buccal

# Rebuild surface BVH & normals on buccal-sculpted merged mesh
edges = set()
for f in faces:
    for i in range(len(f)):
        a, b = f[i], f[(i + 1) % len(f)]
        edges.add((min(a, b), max(a, b)))
tris_list = tris_from_polys(faces)
bvh_merged = BVHTree.FromPolygons([Vector(tuple(map(float, v))) for v in V], tris_list, all_triangles=True)


def surf_project(p):
    loc, nrm, _, dist = bvh_merged.find_nearest(Vector(tuple(p)))
    return np.array(loc, float), np.array(nrm, float), float(dist)


def pick_commissure(sx):
    tgt = np.array([sx * 0.165, 0.080, -0.180])
    cand = [i for i in loop if V[i][0] * sx > 0.05 and -0.02 < V[i][1] < 0.20]
    return min(cand, key=lambda i: float(np.linalg.norm(V[i] - tgt)))


ci = {sx: pick_commissure(sx) for sx in (1, -1)}
# Snap commissure seam vertices symmetrically onto the exact target neighborhood on surface
c_sym = 0.5 * (V[ci[1]] + np.array([-V[ci[-1]][0], V[ci[-1]][1], V[ci[-1]][2]]))
c_tgt_L = np.array([0.1650, 0.0800, -0.1800])
c_blend_L, _, _ = surf_project(0.75 * c_tgt_L + 0.25 * c_sym)
c_blend_L = np.array([0.1650, round(float(c_blend_L[1]), 4), round(float(c_blend_L[2]), 4)])
c_blend_R = np.array([-c_blend_L[0], c_blend_L[1], c_blend_L[2]])

LOG["commissures"] = {
    "L": [round(float(x), 4) for x in c_blend_L],
    "R": [round(float(x), 4) for x in c_blend_R],
}

li = {v: k for k, v in enumerate(loop)}
ia, ib = sorted((li[ci[1]], li[ci[-1]]))
front_path = loop[ia:ib + 1]
if V[front_path[0]][0] < 0:
    front_path = front_path[::-1]  # L (+x) -> R (-x)
raw = V[front_path].copy()
raw[0] = c_blend_L
raw[-1] = c_blend_R

N = 81
lip, path_len = resample_curve(raw, N)
for i in range(N // 2):
    j = N - 1 - i
    m = 0.5 * (lip[i] + np.array([-lip[j][0], lip[j][1], lip[j][2]]))
    lip[i] = m
    lip[j] = np.array([-m[0], m[1], m[2]])
lip[N // 2][0] = 0.0

for _ in range(2):
    Q = [lip[0]]
    for i in range(N - 1):
        Q.append(0.75 * lip[i] + 0.25 * lip[i + 1])
        Q.append(0.25 * lip[i] + 0.75 * lip[i + 1])
    Q.append(lip[-1])
    lip2, _ = resample_curve(np.array(Q), N)
    lip2[0], lip2[-1] = c_blend_L, c_blend_R
    for i in range(1, N - 1):
        p, _, _ = surf_project(lip2[i])
        lip2[i] = p
    for i in range(N // 2):
        j = N - 1 - i
        m = 0.5 * (lip2[i] + np.array([-lip2[j][0], lip2[j][1], lip2[j][2]]))
        lip2[i] = m
        lip2[j] = np.array([-m[0], m[1], m[2]])
    lip2[N // 2][0] = 0.0
    lip = lip2

# Preserve v4 chin-front max_y = 0.49933 at centre columns so JawLength = 0.7128 holds exact!
cen = N // 2
if lip[cen, 1] < 0.4991:
    dy_front = 0.49933 - lip[cen, 1]
    for di in range(-6, 7):
        w_f = math.cos(di / 6.0 * math.pi / 2.0) ** 2
        lip[cen + di, 1] += dy_front * w_f

# Tangent, normal, and tissue-upward surface walk direction per column
tang = np.zeros((N, 3))
nrm = np.zeros((N, 3))
udir = np.zeros((N, 3))
for i in range(N):
    a = lip[max(0, i - 1)]
    b = lip[min(N - 1, i + 1)]
    t = b - a
    tang[i] = t / max(np.linalg.norm(t), 1e-12)
    _, nn, _ = surf_project(lip[i])
    nrm[i] = nn
    u = np.cross(nrm[i], tang[i])
    if np.dot(u, np.array([0.0, 0.20, 1.0])) < 0:
        u = -u
    udir[i] = u / max(np.linalg.norm(u), 1e-12)
# Enforce exact L/R mirror symmetry on nrm and udir
for i in range(N // 2):
    j = N - 1 - i
    nm = 0.5 * (nrm[i] + np.array([-nrm[j, 0], nrm[j, 1], nrm[j, 2]]))
    nm /= max(np.linalg.norm(nm), 1e-12)
    nrm[i] = nm
    nrm[j] = np.array([-nm[0], nm[1], nm[2]])
    um = 0.5 * (udir[i] + np.array([-udir[j, 0], udir[j, 1], udir[j, 2]]))
    um /= max(np.linalg.norm(um), 1e-12)
    udir[i] = um
    udir[j] = np.array([-um[0], um[1], um[2]])
nrm[cen, 0] = 0.0
udir[cen, 0] = 0.0


def walk_surface(p0, d0, dist, record_at):
    p = p0.copy()
    d = d0.copy()
    out = {}
    step = 0.0030
    travelled = 0.0
    rec = sorted(record_at)
    while travelled < dist - 1e-9:
        h = min(step, dist - travelled)
        q = p + d * h
        loc, nn, _ = surf_project(q)
        p = loc
        d = d - nn * float(np.dot(d, nn))
        d /= max(np.linalg.norm(d), 1e-12)
        travelled += h
        while rec and travelled >= rec[0] - 1e-9:
            out[rec.pop(0)] = p.copy()
    return out


# Walk compact body/support rows (narrower at muzzle tip so tis_support meets NoseSeat cleanly!)
rows = {}
for side, sgn in (("tis", +1.0), ("jaw", -1.0)):
    body = np.zeros((N, 3))
    supp = np.zeros((N, 3))
    for i in range(N):
        # Slightly tighter walk right under NoseLeather on upper lip so tis_support stays below z=-0.211
        tip_narrow = 1.0 - 0.42 * (math.cos(min(abs(i - cen) / 8.0, 1.0) * math.pi / 2.0) ** 2) if side == "tis" else 1.0
        d_b = 0.015 * tip_narrow
        d_s = 0.032 * tip_narrow
        got = walk_surface(lip[i], udir[i] * sgn, d_s, [d_b, d_s])
        body[i] = got[d_b]
        supp[i] = got[d_s]
    for _ in range(2):
        body[1:-1] = body[1:-1] + 0.25 * (0.5 * (body[:-2] + body[2:]) - body[1:-1])
        supp[1:-1] = supp[1:-1] + 0.25 * (0.5 * (supp[:-2] + supp[2:]) - supp[1:-1])
    for i in range(1, N - 1):
        body[i], _, _ = surf_project(body[i])
        supp[i], _, _ = surf_project(supp[i])
    for i in range(N // 2):
        j = N - 1 - i
        for R in (body, supp):
            m = 0.5 * (R[i] + np.array([-R[j, 0], R[j, 1], R[j, 2]]))
            R[i] = m
            R[j] = np.array([-m[0], m[1], m[2]])
    body[cen, 0] = 0.0
    supp[cen, 0] = 0.0
    rows[side + "_body"] = body
    rows[side + "_support"] = supp

# Preserve Jaw anterior chin apex y = 0.49933 on jaw_edge
MICRO_SLIT = 0.00018  # 0.36 mm total resting lip micro-slit (< 0.0005 rim-pair detector, 0 BVH overlap!)
lip[cen, 1] = 0.49933
rows["tis_edge"] = lip + udir * MICRO_SLIT
rows["jaw_edge"] = lip - udir * MICRO_SLIT
# Lock jaw_edge centre y = 0.49933 while keeping tis_edge within 0.00040 of jaw_edge
dy_c = 0.49933 - rows["jaw_edge"][cen, 1]
rows["jaw_edge"][cen, 1] += dy_c
rows["tis_edge"][cen, 1] = min(0.49965, rows["tis_edge"][cen, 1] + dy_c)

# Build initial inner margin rows (tis_margin1/2 & jaw_margin1/2)
teeth_clear = np.zeros(N)
for i in range(N):
    du = bvh_tu.find_nearest(Vector(tuple(lip[i])))[3]
    dl = bvh_tl.find_nearest(Vector(tuple(lip[i])))[3]
    teeth_clear[i] = min(float(du), float(dl))
depth_cap = np.clip(0.50 * teeth_clear / 0.020, 0.22, 1.0)


def end_taper(i):
    t = min(i, N - 1 - i) / (0.16 * N)
    t = min(1.0, max(0.0, t))
    return 0.35 + 0.65 * (t * t * (3.0 - 2.0 * t))


for side, zturn, rim_key in (("tis", +1.0, "tis_edge"), ("jaw", -1.0, "jaw_edge")):
    m1 = np.zeros((N, 3))
    m2 = np.zeros((N, 3))
    rim_r = rows[rim_key]
    for i in range(N):
        tp = end_taper(i) * depth_cap[i]
        d1 = -nrm[i] * 0.30 + np.array([0.0, -0.25, zturn * 0.88])
        d1 /= np.linalg.norm(d1)
        m1[i] = rim_r[i] + d1 * (0.0095 * tp)
        d2 = -nrm[i] * 0.25 + np.array([0.0, -0.78, zturn * 0.50])
        d2 /= np.linalg.norm(d2)
        m2[i] = m1[i] + d2 * (0.0095 * tp)
    rows[side + "_margin1"] = m1
    rows[side + "_margin2"] = m2

# CRITICAL REQ 5: Apply commissure PINCH FIRST, BEFORE margin & dental separation!
PINCH = [0.76, 0.52, 0.32, 0.17, 0.07]
for k in ("tis_support", "tis_body", "tis_margin1", "tis_margin2"):
    R = rows[k]
    for c, w in enumerate(PINCH):
        R[c] = (1.0 - w) * R[c] + w * rows["tis_edge"][0]
        R[N - 1 - c] = (1.0 - w) * R[N - 1 - c] + w * rows["tis_edge"][-1]
    rows[k] = R

for k in ("jaw_support", "jaw_body", "jaw_margin1", "jaw_margin2"):
    R = rows[k]
    for c, w in enumerate(PINCH):
        R[c] = (1.0 - w) * R[c] + w * rows["jaw_edge"][0]
        R[N - 1 - c] = (1.0 - w) * R[N - 1 - c] + w * rows["jaw_edge"][-1]
    rows[k] = R

# POST-PINCH Margin Separation & Dental Clearance Pass!
# 1. Enforce strict half-space separation along udir[i] so tis_* > lip[i] + clear and jaw_* < lip[i] - clear
for i in range(N):
    u_ax = udir[i]
    for rk, min_off in (("tis_margin1", 0.0022), ("tis_margin2", 0.0038),
                        ("tis_body", 0.0030), ("tis_support", 0.0062)):
        off = float(np.dot(rows[rk][i] - lip[i], u_ax))
        if off < min_off:
            rows[rk][i] += u_ax * (min_off - off)
    for rk, min_off in (("jaw_margin1", 0.0022), ("jaw_margin2", 0.0038),
                        ("jaw_body", 0.0030), ("jaw_support", 0.0062)):
        off = float(np.dot(lip[i] - rows[rk][i], u_ax))
        if off < min_off:
            rows[rk][i] -= u_ax * (min_off - off)

# 2. Push margin vertices clear of TeethUpper, TeethLower, and Tongue (>= 0.0040 L)
for _ in range(6):
    for rk in ("tis_margin1", "tis_margin2", "jaw_margin1", "jaw_margin2"):
        R = rows[rk]
        is_tis = rk.startswith("tis")
        for i in range(N):
            for tree in (bvh_tu, bvh_tl, bvh_tg):
                loc, _, _, dist = tree.find_nearest(Vector(tuple(R[i])))
                if dist is not None and dist < 0.0042:
                    # Push outward toward buccal/labial surface normal nrm[i] and away from tooth
                    push_dir = R[i] - np.array(loc, float)
                    pn = float(np.linalg.norm(push_dir))
                    if pn < 1e-6:
                        push_dir = nrm[i].copy()
                    else:
                        push_dir = 0.65 * (push_dir / pn) + 0.35 * nrm[i]
                        push_dir /= max(np.linalg.norm(push_dir), 1e-12)
                    R[i] += push_dir * (0.0046 - float(dist))
            # Keep margin vertices tucked behind the lip rim in +y so nose_y=0.5000 & jaw_max_y=0.49933 hold exact!
            max_y_i = lip[i, 1] - 0.0010
            if R[i, 1] > max_y_i:
                R[i, 1] = max_y_i
            # Re-verify half-space separation after tooth push
            u_ax = udir[i]
            min_off = 0.0020 if rk.endswith("1") else 0.0035
            if is_tis:
                off = float(np.dot(R[i] - lip[i], u_ax))
                if off < min_off:
                    R[i] += u_ax * (min_off - off)
            else:
                off = float(np.dot(lip[i] - R[i], u_ax))
                if off < min_off:
                    R[i] -= u_ax * (min_off - off)
            if R[i, 1] > max_y_i:
                R[i, 1] = max_y_i
        # Re-symmetrise L/R
        for i in range(N // 2):
            j = N - 1 - i
            m = 0.5 * (R[i] + np.array([-R[j, 0], R[j, 1], R[j, 2]]))
            R[i] = m
            R[j] = np.array([-m[0], m[1], m[2]])
        R[cen, 0] = 0.0
        rows[rk] = R

# Clamp body/support anterior y <= 0.4992 so chin/nose rulers stay locked to v4!
for rk in ("tis_body", "tis_support", "jaw_body", "jaw_support"):
    rows[rk][:, 1] = np.minimum(rows[rk][:, 1], 0.49920)

# Philtrum pinch on centre columns of tis_body and tis_support (edge row stays unpinched per BUILD_V5.md!)
for rk, depth in (("tis_body", 0.0028), ("tis_support", 0.0026)):
    R = rows[rk]
    for di in range(-3, 4):
        wgt = math.cos(di / 3.0 * math.pi / 2.0) ** 2
        R[cen + di] = R[cen + di] - nrm[cen + di] * (depth * wgt)
    R[cen, 0] = 0.0
    rows[rk] = R

# Delete faces inside geodesic band around lip line on merged mesh
segs_a, segs_b = lip[:-1], lip[1:]
segd = segs_b - segs_a
seglen = np.linalg.norm(segd, axis=1)
cum = np.concatenate([[0.0], np.cumsum(seglen)])
tot = cum[-1]


def lip_overshoot(P):
    M = len(P)
    dist = np.full(M, 1e9)
    over = np.zeros(M)
    for s in range(len(segs_a)):
        a, ab = segs_a[s], segd[s]
        traw = np.einsum("ij,j->i", P - a, ab) / max(float(ab @ ab), 1e-12)
        tt = np.clip(traw, 0.0, 1.0)
        q = a + tt[:, None] * ab
        d = np.linalg.norm(P - q, axis=1)
        upd = d < dist
        if upd.any():
            dist[upd] = d[upd]
            ov = np.where(s == 0, np.maximum(0.0, -traw) * seglen[s], 0.0)
            ov = np.where(s == len(segs_a) - 1, np.maximum(ov, np.maximum(0.0, traw - 1.0) * seglen[s]), ov)
            over[upd] = ov[upd]
    return over


src_s = {}
for i in range(N):
    d = np.linalg.norm(V - lip[i], axis=1)
    for vi in np.where(d < 0.011)[0]:
        s_i = i / (N - 1)
        if vi not in src_s or abs(s_i - 0.5) < abs(src_s[vi] - 0.5):
            src_s[vi] = s_i

gadj = defaultdict(list)
for a, b in edges:
    w = float(np.linalg.norm(V[a] - V[b]))
    gadj[a].append((b, w))
    gadj[b].append((a, w))
gdist = np.full(NV, np.inf)
slab = np.full(NV, -1.0)
pq = []
for vi, s_i in src_s.items():
    gdist[vi] = 0.0
    slab[vi] = s_i
    heapq.heappush(pq, (0.0, vi))
while pq:
    du, u = heapq.heappop(pq)
    if du > gdist[u] + 1e-12:
        continue
    for w, wt in gadj[u]:
        nd = du + wt
        if nd < gdist[w] - 1e-12:
            gdist[w] = nd
            slab[w] = slab[u]
            heapq.heappush(pq, (nd, w))

fcent = np.array([V[list(f)].mean(axis=0) for f in faces])
fover = lip_overshoot(fcent)


def lip_thr(s):
    u = min(abs(s), abs(1.0 - s)) / 0.12
    u = min(1.0, max(0.0, u))
    base_t = 0.038 * (0.72 + 0.28 * (u * u * (3.0 - 2.0 * u)))
    # Narrower near muzzle tip so dorsal NoseLeather area stays intact for NoseSeat
    mid_u = max(0.0, 1.0 - abs(s - 0.5) / 0.12)
    return base_t * (1.0 - 0.22 * mid_u)


def face_delete_lip(fi, f):
    if fover[fi] > 0.008:
        return False
    if any(np.isinf(gdist[i]) for i in f):
        return False
    # Protect upper nose tip above z = -0.205
    if fcent[fi, 1] > 0.45 and fcent[fi, 2] > -0.204:
        return False
    sf = float(np.mean([slab[i] for i in f]))
    return all(gdist[i] < lip_thr(sf) for i in f)


del_mask = np.array([face_delete_lip(fi, f) for fi, f in enumerate(faces)])
keep_faces = [f for f, d in zip(faces, del_mask) if not d]
keep_owner = [o for o, d in zip(face_owner, del_mask) if not d]


def find_boundary_loops(flist):
    ecnt = Counter()
    for f in flist:
        for i in range(len(f)):
            a, b = f[i], f[(i + 1) % len(f)]
            ecnt[(min(a, b), max(a, b))] += 1
    bnd = [e for e, c in ecnt.items() if c == 1]
    hadj = defaultdict(list)
    for a, b in bnd:
        hadj[a].append(b)
        hadj[b].append(a)
    seen = set()
    lps = []
    for s0 in sorted(hadj):
        if s0 in seen:
            continue
        lp = [s0]
        seen.add(s0)
        prv, cur_ = -1, s0
        while True:
            nxt = [w for w in hadj[cur_] if w != prv]
            if not nxt:
                break
            w = nxt[0]
            if w == s0 or w in seen:
                break
            lp.append(w)
            seen.add(w)
            prv, cur_ = cur_, w
        lps.append(lp)
    return lps, hadj


loops, hole_adj = find_boundary_loops(keep_faces)
hole_loop = min(loops, key=lambda lp: float(np.mean([np.min(np.linalg.norm(lip - V[p], axis=1)) for p in lp])))
_hs = set(hole_loop)

newV = []


def add_new(p):
    newV.append(np.array(p, float))
    return NV + len(newV) - 1


grid = {}
for name in ("tis_support", "tis_body", "tis_edge", "tis_margin1", "tis_margin2",
             "jaw_margin2", "jaw_margin1", "jaw_edge", "jaw_body", "jaw_support"):
    grid[name] = [add_new(rows[name][i]) for i in range(N)]

cage_loop = grid["tis_support"] + grid["jaw_support"][::-1]
new_faces = []


def add_quad(a, b, c, d, owner):
    new_faces.append(((a, b, c, d), owner))


for r0, r1, owner in (
    ("tis_support", "tis_body", "T"),
    ("tis_body", "tis_edge", "T"),
    ("tis_edge", "tis_margin1", "T"),
    ("tis_margin1", "tis_margin2", "T"),
    ("jaw_margin2", "jaw_margin1", "J"),
    ("jaw_margin1", "jaw_edge", "J"),
    ("jaw_edge", "jaw_body", "J"),
    ("jaw_body", "jaw_support", "J"),
):
    A, B = grid[r0], grid[r1]
    for i in range(N - 1):
        add_quad(A[i], A[i + 1], B[i + 1], B[i], owner)
N_GRID = len(new_faces)

# Bridge hole_loop <-> cage_loop
Vall_tmp = np.vstack([V, np.array(newV)])
bm = bmesh.new()
bv = {}
for idx in hole_loop + cage_loop:
    bv[idx] = bm.verts.new(tuple(map(float, Vall_tmp[idx])))
for lp in (hole_loop, cage_loop):
    for a, b in zip(lp, lp[1:] + lp[:1]):
        bm.edges.new((bv[a], bv[b]))
bm.verts.ensure_lookup_table()
bm.edges.ensure_lookup_table()
res_br = bmesh.ops.bridge_loops(bm, edges=list(bm.edges))
inv = {v: i for i, v in bv.items()}
bridge = [tuple(inv[v] for v in f.verts) for f in res_br["faces"]]
bm.free()

# Bridge owner vote + propagation
hole_vote = {}
for f, o in zip(keep_faces, keep_owner):
    for i in f:
        if i in _hs:
            hole_vote.setdefault(i, {"T": 0, "J": 0})[o] += 1
cage_vote = {i: "T" for i in grid["tis_support"]}
cage_vote.update({i: "J" for i in grid["jaw_support"]})
NB = len(bridge)
b_owner = [None] * NB
for bi, t in enumerate(bridge):
    s = 0
    for i in t:
        if i in hole_vote:
            vv = hole_vote[i]
            s += (1 if vv["J"] > vv["T"] else -1 if vv["T"] > vv["J"] else 0)
        elif i in cage_vote:
            s += (1 if cage_vote[i] == "J" else -1)
    if s > 0:
        b_owner[bi] = "J"
    elif s < 0:
        b_owner[bi] = "T"

edge2b = defaultdict(list)
for bi, t in enumerate(bridge):
    for k in range(len(t)):
        a, b = t[k], t[(k + 1) % len(t)]
        edge2b[(min(a, b), max(a, b))].append(bi)
dq = deque(bi for bi in range(NB) if b_owner[bi] is not None)
while dq:
    bi = dq.popleft()
    t = bridge[bi]
    for k in range(len(t)):
        a, b = t[k], t[(k + 1) % len(t)]
        for nb_ in edge2b[(min(a, b), max(a, b))]:
            if b_owner[nb_] is None:
                b_owner[nb_] = b_owner[bi]
                dq.append(nb_)
for bi, t in enumerate(bridge):
    if b_owner[bi] is None:
        fcen = Vall_tmp[list(t)].mean(axis=0)
        b_owner[bi] = "J" if fcen[2] < -0.18 else "T"

for t, o in zip(bridge, b_owner):
    new_faces.append((tuple(t), o))

Vall = Vall_tmp
all_faces = list(keep_faces) + [f for f, _ in new_faces]
all_owner = list(keep_owner) + [o for _, o in new_faces]

# Consistent orientation per object (T and J oriented separately from kept faces!)
def orient_faces_from_seeds(flist, seed_count):
    nf = len(flist)
    emap = defaultdict(list)
    for fi, f in enumerate(flist):
        for i in range(len(f)):
            a, b = f[i], f[(i + 1) % len(f)]
            emap[(min(a, b), max(a, b))].append((fi, 1 if a < b else -1))
    flp = [None] * nf
    for fi in range(seed_count):
        flp[fi] = False
    q = deque(range(seed_count))
    while q:
        fi = q.popleft()
        f = flist[fi]
        for i in range(len(f)):
            a, b = f[i], f[(i + 1) % len(f)]
            key = (min(a, b), max(a, b))
            mydir = (1 if a < b else -1) * (-1 if flp[fi] else 1)
            for fj, dj in emap[key]:
                if fj == fi or flp[fj] is not None:
                    continue
                flp[fj] = (dj != -mydir)
                q.append(fj)
    return [tuple(reversed(f)) if flp[fi] else f for fi, f in enumerate(flist)]


def extract_object_data(owner_tag, shift):
    kept_sub = [f for f, o in zip(keep_faces, keep_owner) if o == owner_tag]
    new_sub = [f for f, o in new_faces if o == owner_tag]
    comb = orient_faces_from_seeds(kept_sub + new_sub, len(kept_sub))
    pool, nv, nf = {}, [], []
    for f in comb:
        row = []
        for idx in f:
            if idx not in pool:
                pool[idx] = len(nv)
                nv.append(tuple(Vall[idx] - shift))
            row.append(pool[idx])
        nf.append(tuple(row))
    return np.array(nv, float), nf, pool


tis_nv, tis_nf, tis_pool = extract_object_data("T", np.zeros(3))
jaw_nv, jaw_nf, jaw_pool = extract_object_data("J", HINGE)

# Track LipCage vertex indices directly through every TissueHead surgery!
tis_lipcage_idx = {tis_pool[grid[nm][i]]
                   for nm in ("tis_support", "tis_body", "tis_edge", "tis_margin1", "tis_margin2")
                   for i in range(N) if grid[nm][i] in tis_pool}
tis_philtrum_cage_idx = {tis_pool[grid[nm][cen + di]]
                         for nm in ("tis_support", "tis_body", "tis_edge")
                         for di in range(-3, 4) if grid[nm][cen + di] in tis_pool}
jaw_lipcage_idx = sorted({jaw_pool[grid[nm][i]]
                          for nm in ("jaw_support", "jaw_body", "jaw_edge", "jaw_margin1", "jaw_margin2")
                          for i in range(N) if grid[nm][i] in jaw_pool})
jaw_philtrum_idx = sorted({jaw_pool[grid[nm][cen + di]]
                           for nm in ("jaw_support", "jaw_body", "jaw_edge")
                           for di in range(-3, 4) if grid[nm][cen + di] in jaw_pool})

# Clamp jaw anterior y <= 0.49933 exact so JawLength = 0.7128 matches v4!
jaw_world_y = jaw_nv[:, 1] + HINGE[1]
over_jy = jaw_world_y > 0.49933
if over_jy.any():
    jaw_nv[over_jy, 1] = 0.49933 - HINGE[1]

swap_mesh(JAW, jaw_nv, jaw_nf, "TissueClay")
LOG["jaw_after_lipcage"] = {"verts": len(jaw_nv), "faces": len(jaw_nf)}


# ==============================================================================
# 4. TissueHead Surgery Helper: Clean Patch Cut + Non-Folding DP Annulus Bridge
# ==============================================================================
# Smooth out v4's old sunken medial eyeball pit around (+-0.1311, 0.08155, -0.00788)
# (where 424 v4 vertices dipped behind the old narrow-spaced eyeballs) BEFORE cutting
# the new Interorbital=0.19 sockets, keeping midline x=0 (OrbitRise) 100% untouched!
def smooth_old_eye_pits(V_mesh, F_mesh):
    V_out = V_mesh.copy()
    adj_m = defaultdict(set)
    for f in F_mesh:
        for k in range(len(f)):
            a, b = f[k], f[(k + 1) % len(f)]
            adj_m[a].add(b)
            adj_m[b].add(a)
    bnd_lps, _ = find_boundary_loops(F_mesh)
    bnd_s = {v for lp in bnd_lps for v in lp}
    c_old_L = np.array([+0.13109, 0.08155, -0.00788])
    c_old_R = np.array([-0.13109, 0.08155, -0.00788])
    dL = np.linalg.norm(V_out - c_old_L, axis=1)
    dR = np.linalg.norm(V_out - c_old_R, axis=1)
    d_min = np.minimum(dL, dR)
    w_pit = (1.0 - sstep(d_min, 0.052, 0.092)) * sstep(np.abs(V_out[:, 0]), 0.055, 0.085)
    for i in bnd_s:
        w_pit[i] = 0.0
    pit_idx = np.where(w_pit > 1e-3)[0]
    for _ in range(14):
        nxt = V_out.copy()
        for vi in pit_idx:
            nbrs = list(adj_m[vi])
            if nbrs:
                avg = V_out[nbrs].mean(axis=0)
                nxt[vi] = V_out[vi] + 0.55 * w_pit[vi] * (avg - V_out[vi])
        V_out = nxt
    return V_out


tis_nv = smooth_old_eye_pits(tis_nv, tis_nf)
tis_v4_arr = smooth_old_eye_pits(np.array(tis_v0, float), tis_f0)
bvh_tis_v4 = make_bvh(tis_v4_arr, tis_f0)


def tis_project(p):
    loc, nrm, _, dist = bvh_tis_v4.find_nearest(Vector(tuple(p)))
    return np.array(loc, float), np.array(nrm, float), float(dist)


def newell_normal(pts):
    c = pts.mean(axis=0)
    acc = np.zeros(3)
    M = len(pts)
    for k in range(M):
        acc += np.cross(pts[k] - c, pts[(k + 1) % M] - c)
    n = float(np.linalg.norm(acc))
    return acc / max(n, 1e-12)


def bridge_annulus_dp(V_comb, inner_lp, outer_lp, ref_axis):
    """Triangulates the annulus between inner_lp (patch border) and outer_lp (mesh hole)
    using cyclic dynamic programming that penalises normal flips & degenerate triangles."""
    A = list(inner_lp)
    B = list(outer_lp)
    if np.dot(newell_normal(V_comb[A]), ref_axis) < 0:
        A = A[::-1]
    if np.dot(newell_normal(V_comb[B]), ref_axis) < 0:
        B = B[::-1]

    P, Q = len(A), len(B)
    d0 = np.linalg.norm(V_comb[B] - V_comb[A[0]], axis=1)
    j_best = int(np.argmin(d0))
    B = B[j_best:] + B[:j_best]

    PA = V_comb[A]
    PB = V_comb[B]
    # Precompute local reference normals for A and B vertices
    NA = np.array([tis_project(p)[1] for p in PA])
    NB_n = np.array([tis_project(p)[1] for p in PB])

    def tri_cost(u_pt, v_pt, w_pt, n_ref, chord_len):
        cr = np.cross(v_pt - u_pt, w_pt - u_pt)
        area2 = float(np.dot(cr, cr))
        if area2 < 1e-14:
            return 1e6
        nt = cr / math.sqrt(area2)
        al = float(np.dot(nt, n_ref))
        pen = (50.0 * (0.35 - al)) if al < 0.35 else (0.12 * (1.0 - al))
        return chord_len + pen

    dp = np.full((P + 1, Q + 1), 1e12)
    parent = np.zeros((P + 1, Q + 1), dtype=np.int8)
    dp[0, 0] = 0.0
    for i in range(P + 1):
        for j in range(Q + 1):
            cur = dp[i, j]
            if cur >= 1e11:
                continue
            ai = i % P
            bj = j % Q
            if i < P:
                ai1 = (i + 1) % P
                n_ref = NA[ai] + NA[ai1] + NB_n[bj]
                n_ref /= max(float(np.linalg.norm(n_ref)), 1e-12)
                ch = float(np.linalg.norm(PA[ai1] - PB[bj]))
                c1 = cur + tri_cost(PA[ai], PB[bj], PA[ai1], n_ref, ch)
                if c1 < dp[i + 1, j]:
                    dp[i + 1, j] = c1
                    parent[i + 1, j] = 1
            if j < Q:
                bj1 = (j + 1) % Q
                n_ref = NA[ai] + NB_n[bj] + NB_n[bj1]
                n_ref /= max(float(np.linalg.norm(n_ref)), 1e-12)
                ch = float(np.linalg.norm(PA[ai] - PB[bj1]))
                c2 = cur + tri_cost(PA[ai], PB[bj], PB[bj1], n_ref, ch)
                if c2 < dp[i, j + 1]:
                    dp[i, j + 1] = c2
                    parent[i, j + 1] = 2

    tris = []
    i, j = P, Q
    while i > 0 or j > 0:
        step = int(parent[i, j])
        if step == 1:
            i -= 1
            tris.append((A[i % P], B[j % Q], A[(i + 1) % P]))
        else:
            j -= 1
            tris.append((A[i % P], B[j % Q], B[(j + 1) % Q]))
    return tris


def graft_patch_into_mesh(V_in, F_in, protected_idx_set, delete_pred, patch_verts, patch_faces, patch_outer_loop, ref_axis):
    """Deletes connected faces where ANY vertex/centroid matches delete_pred (never touching
    protected_idx_set), bridges hole_lp to patch_outer_loop via non-folding DP triangulation,
    and returns (nv, nf, patch_mapped_idx, pool_remap)."""
    del_flags = []
    for f in F_in:
        if any(v in protected_idx_set for v in f):
            del_flags.append(False)
            continue
        pts = V_in[list(f)]
        del_flags.append(bool(delete_pred(pts)))

    del_set = {fi for fi, fl in enumerate(del_flags) if fl}
    if not del_set:
        raise RuntimeError("graft_patch_into_mesh: delete_pred matched 0 faces")
    ef = defaultdict(list)
    for fi in del_set:
        f = F_in[fi]
        for k in range(len(f)):
            a, b = f[k], f[(k + 1) % len(f)]
            ef[(min(a, b), max(a, b))].append(fi)
    comp_best = set()
    visited = set()
    for fi in del_set:
        if fi in visited:
            continue
        comp = {fi}
        q = deque([fi])
        visited.add(fi)
        while q:
            u = q.popleft()
            f = F_in[u]
            for k in range(len(f)):
                a, b = f[k], f[(k + 1) % len(f)]
                for w in ef[(min(a, b), max(a, b))]:
                    if w not in visited:
                        visited.add(w)
                        comp.add(w)
                        q.append(w)
        if len(comp) > len(comp_best):
            comp_best = comp

    # Clean peninsulas & pinch vertices on boundary
    changed = True
    while changed:
        changed = False
        kept_tmp = [f for fi, f in enumerate(F_in) if fi not in comp_best]
        ec = Counter()
        for f in kept_tmp:
            for k in range(len(f)):
                a, b = f[k], f[(k + 1) % len(f)]
                ec[(min(a, b), max(a, b))] += 1
        deg = Counter()
        for (a, b), c in ec.items():
            if c == 1:
                deg[a] += 1
                deg[b] += 1
        pinch_v = {v for v, d in deg.items() if d > 2}
        for fi, f in enumerate(F_in):
            if fi in comp_best or any(v in protected_idx_set for v in f):
                continue
            pts = V_in[list(f)]
            bnd_cnt = sum(1 for k in range(len(f)) if ec[(min(f[k], f[(k + 1) % len(f)]), max(f[k], f[(k + 1) % len(f)]))] == 1)
            if bnd_cnt >= len(f) - 1:
                comp_best.add(fi)
                changed = True
            elif pinch_v and any(v in pinch_v for v in f) and np.linalg.norm(pts.mean(axis=0) - patch_verts.mean(axis=0)) < 0.18:
                comp_best.add(fi)
                changed = True

    kept_F = [f for fi, f in enumerate(F_in) if fi not in comp_best]
    lps, _ = find_boundary_loops(kept_F)
    p_center = patch_verts[patch_outer_loop].mean(axis=0)
    hole_lp = min(lps, key=lambda lp: float(np.linalg.norm(V_in[lp].mean(axis=0) - p_center)))

    base_n = len(V_in)
    V_comb = np.vstack([V_in, patch_verts])
    outer_global = [base_n + i for i in patch_outer_loop]
    patch_F_global = [tuple(base_n + i for i in f) for f in patch_faces]

    br_faces = bridge_annulus_dp(V_comb, outer_global, hole_lp, ref_axis)
    oriented = orient_faces_from_seeds(kept_F + patch_F_global + br_faces, len(kept_F))

    pool, nv, nf = {}, [], []
    for f in oriented:
        row = []
        for idx in f:
            if idx not in pool:
                pool[idx] = len(nv)
                nv.append(V_comb[idx])
            row.append(pool[idx])
        nf.append(tuple(row))
    patch_mapped = [pool[base_n + i] for i in range(len(patch_verts)) if (base_n + i) in pool]
    return np.array(nv, float), nf, patch_mapped, pool


def remap_set(idx_set, pool):
    return {pool[i] for i in idx_set if i in pool}


lps_init, _ = find_boundary_loops(tis_nf)
protected_tis_idx = set(tis_lipcage_idx) | {v for lp in lps_init for v in lp}


# ==============================================================================
# 5. Temple-to-Temple Stop Break-Line Loop (Req 4, F-M1)
# ==============================================================================
# Positioned cleanly at y_mid = 0.244 (curving to 0.214 at temples |x|=0.115),
# strictly posterior to ycan = 0.2908 and strictly anterior to orbital sockets!
N_STOP_COLS = 25
N_STOP_ROWS = 5
xs_stop = np.linspace(0.112, -0.112, N_STOP_COLS)
stop_offsets = [-0.013, -0.0065, 0.000, +0.0065, +0.013]
stop_pts = []
for ri, dy_off in enumerate(stop_offsets):
    for ci_s, xv in enumerate(xs_stop):
        y_base = 0.244 - 0.028 * ((xv / 0.112) ** 2) + dy_off
        seed = np.array([xv, y_base, 0.14 - 0.35 * abs(xv)])
        loc, nn, _ = tis_project(seed)
        if ri == 2:
            loc = loc - nn * (0.0012 * (1.0 - 0.5 * (xv / 0.112) ** 2))
        stop_pts.append(loc)
stop_pts = np.array(stop_pts, float).reshape(N_STOP_ROWS, N_STOP_COLS, 3)
for ri in range(N_STOP_ROWS):
    for c in range(N_STOP_COLS // 2):
        j = N_STOP_COLS - 1 - c
        m = 0.5 * (stop_pts[ri, c] + np.array([-stop_pts[ri, j, 0], stop_pts[ri, j, 1], stop_pts[ri, j, 2]]))
        stop_pts[ri, c] = m
        stop_pts[ri, j] = np.array([-m[0], m[1], m[2]])
    stop_pts[ri, N_STOP_COLS // 2, 0] = 0.0

stop_flat = stop_pts.reshape(-1, 3)
stop_faces = []
for ri in range(N_STOP_ROWS - 1):
    for c in range(N_STOP_COLS - 1):
        a = ri * N_STOP_COLS + c
        b = a + 1
        d = (ri + 1) * N_STOP_COLS + c
        e = d + 1
        stop_faces.append((a, b, e, d))

stop_outer = (
    [0 * N_STOP_COLS + c for c in range(N_STOP_COLS)]
    + [ri * N_STOP_COLS + (N_STOP_COLS - 1) for ri in range(1, N_STOP_ROWS)]
    + [(N_STOP_ROWS - 1) * N_STOP_COLS + c for c in range(N_STOP_COLS - 2, -1, -1)]
    + [ri * N_STOP_COLS + 0 for ri in range(N_STOP_ROWS - 2, 0, -1)]
)


def del_stop(pts):
    x, y, z = pts[:, 0], pts[:, 1], pts[:, 2]
    yc = 0.244 - 0.028 * np.clip((x / 0.112) ** 2, 0.0, 1.8)
    return np.any((np.abs(x) < 0.117) & (np.abs(y - yc) < 0.0175) & (z > 0.032))


tis_nv, tis_nf, stop_mapped, pool_s = graft_patch_into_mesh(
    tis_nv, tis_nf, protected_tis_idx, del_stop, stop_flat, stop_faces, stop_outer,
    np.array([0.0, 0.30, 0.95]),
)
tis_lipcage_idx = remap_set(tis_lipcage_idx, pool_s)
tis_philtrum_cage_idx = remap_set(tis_philtrum_cage_idx, pool_s)
stop_idx_set = set(stop_mapped)
protected_tis_idx = remap_set(protected_tis_idx, pool_s) | stop_idx_set
LOG["after_stop_loop"] = {"verts": len(tis_nv), "faces": len(tis_nf)}


# ==============================================================================
# 6. Dense Mystacial WhiskerPad Patches L & R (Req 4, F-M10)
# ==============================================================================
# Strictly inside smooth lateral muzzle wall: y in [0.318, 0.420] (> ycan=0.2908, < NoseSeat=0.448)
# and z in [-0.152, -0.088] (well above LipCage seam z ~ -0.195 -> 0 boundary clamping!).
WP_NY, WP_NZ = 13, 11
wp_ys = np.linspace(0.318, 0.420, WP_NY)
wp_zs = np.linspace(-0.152, -0.088, WP_NZ)

wpL_grid = np.zeros((WP_NZ, WP_NY, 3))
for iz, zv in enumerate(wp_zs):
    for iy, yv in enumerate(wp_ys):
        seed = np.array([0.14, yv, zv])
        loc, nn, _ = tis_project(seed)
        wy_i = math.sin(iy / (WP_NY - 1) * math.pi) ** 1.5
        wz_i = math.sin(iz / (WP_NZ - 1) * math.pi) ** 1.5
        loc = loc + nn * (0.0016 * wy_i * wz_i)
        wpL_grid[iz, iy] = loc

anchor_iz = [2, 4, 6, 8]
anchor_iy = [2, 4, 6, 8, 10]
wp_idx_sets = {"L": set(), "R": set()}
wp_anc_sets = {"L": set(), "R": set()}

for side, sx in (("L", +1.0), ("R", -1.0)):
    G = wpL_grid.copy()
    if sx < 0:
        G[:, :, 0] *= -1.0
        G = G[:, ::-1, :]
    flat = G.reshape(-1, 3)
    anc_local = {
        iz * WP_NY + (iy if sx > 0 else (WP_NY - 1 - iy))
        for iz in anchor_iz for iy in anchor_iy
    }
    pfaces = []
    for iz in range(WP_NZ - 1):
        for iy in range(WP_NY - 1):
            a = iz * WP_NY + iy
            b = a + 1
            d = (iz + 1) * WP_NY + iy
            e = d + 1
            pfaces.append((a, b, e, d))
    outer = (
        [0 * WP_NY + iy for iy in range(WP_NY)]
        + [iz * WP_NY + (WP_NY - 1) for iz in range(1, WP_NZ)]
        + [(WP_NZ - 1) * WP_NY + iy for iy in range(WP_NY - 2, -1, -1)]
        + [iz * WP_NY + 0 for iz in range(WP_NZ - 2, 0, -1)]
    )

    def del_wp(pts, sx=sx):
        x, y, z = pts[:, 0], pts[:, 1], pts[:, 2]
        return np.any((x * sx > 0.042) & (y > 0.314) & (y < 0.424) & (z > -0.156) & (z < -0.084))

    base_before = len(tis_nv)
    tis_nv, tis_nf, wp_mapped, pool_w = graft_patch_into_mesh(
        tis_nv, tis_nf, protected_tis_idx, del_wp, flat, pfaces, outer,
        np.array([sx * 0.88, 0.32, 0.35]),
    )
    tis_lipcage_idx = remap_set(tis_lipcage_idx, pool_w)
    tis_philtrum_cage_idx = remap_set(tis_philtrum_cage_idx, pool_w)
    stop_idx_set = remap_set(stop_idx_set, pool_w)
    for prev_s in ("L", "R"):
        wp_idx_sets[prev_s] = remap_set(wp_idx_sets[prev_s], pool_w)
        wp_anc_sets[prev_s] = remap_set(wp_anc_sets[prev_s], pool_w)
    wp_idx_sets[side] = set(wp_mapped)
    wp_anc_sets[side] = {pool_w[base_before + loc_i] for loc_i in anc_local if (base_before + loc_i) in pool_w}
    protected_tis_idx = remap_set(protected_tis_idx, pool_w) | wp_idx_sets[side]

LOG["after_whisker_pads"] = {"verts": len(tis_nv), "faces": len(tis_nf)}


# ==============================================================================
# 7. Recessed NoseSeat Groove in TissueHead, Continuous Philtrum & NoseLeather (Req 3)
# ==============================================================================
# Sculpt a smooth concave NoseSeat depression in TissueHead right under NoseLeather's
# footprint (|x| <= 0.046, z in [-0.219, -0.150], y > 0.450) while preserving the dorsal
# nasal tip ridge above z = -0.146 at max_y = 0.5000 (so L = 1.0000 holds exact!),
# AND run the continuous Philtrum midline crease from NoseSeat's ventral notch (-0.220)
# all the way down through LipCage's tis_support, tis_body, and tis_edge!
nose_seat_indices = []
philtrum_upper_indices = []

for vi in range(len(tis_nv)):
    x, y, z = tis_nv[vi]
    if y > 0.445 and abs(x) < 0.054 and -0.223 <= z <= -0.146:
        # Elliptical planum footprint centered at (0, z=-0.186) with rx=0.045, rz=0.033
        u_ell = math.sqrt((x / 0.045) ** 2 + ((z - (-0.186)) / 0.033) ** 2)
        if u_ell < 1.12:
            nose_seat_indices.append(vi)
            # Smooth concave seat dish (inset 0.0055 L inside rim, raised slightly at rim lip)
            w_in = 1.0 - sstep(u_ell, 0.65, 1.08)
            _, nn, _ = tis_project(tis_nv[vi])
            tis_nv[vi] = tis_nv[vi] - nn * (0.0052 * w_in)
    # Continuous Philtrum midline groove from NoseSeat bottom (z=-0.221) down to LipCage (z=-0.236)
    if y > 0.465 and abs(x) < 0.019 and -0.238 <= z <= -0.205:
        philtrum_upper_indices.append(vi)
        # Only pinch vertices not already pinched in LipCage (above z=-0.224)
        if z > -0.223:
            w_px = math.cos(min(abs(x) / 0.018, 1.0) * math.pi / 2.0) ** 2
            w_pz = 1.0 - sstep(z, -0.212, -0.203)
            tis_nv[vi, 1] -= 0.0024 * w_px * w_pz

# Lock exact y <= 0.50000 and dorsal tip ridge max_y = 0.50000 so L = 1.0000 holds exact!
tis_nv[:, 1] = np.minimum(tis_nv[:, 1], 0.50000)
top_tip = np.where((tis_nv[:, 1] > 0.493) & (tis_nv[:, 2] > -0.148) & (np.abs(tis_nv[:, 0]) < 0.035))[0]
if len(top_tip):
    dy_t = 0.50000 - float(tis_nv[top_tip, 1].max())
    tis_nv[top_tip, 1] += dy_t

# Rebuild NoseLeather seated flush inside TissueHead's recessed NoseSeat groove,
# with two open recessed nostril pocket loops + midline philtrum groove!
bvh_tis_nose = make_bvh(tis_nv, tis_nf)


def nose_seat_proj(x, z):
    # Raycast / project from anterior (+y) onto TissueHead's recessed NoseSeat
    seed = Vector((x, 0.52, z))
    hit = bvh_tis_nose.ray_cast(seed, Vector((0.0, -1.0, 0.0)), 0.12)
    if hit[0] is not None:
        return np.array(hit[0], float)
    loc, _, _, _ = bvh_tis_nose.find_nearest(Vector((x, 0.49, z)))
    return np.array(loc, float)


# Build clean mirror-symmetric NoseLeather mesh:
# Start with a regular (NX=21, NZ=15) planum cap seated onto NoseSeat (rx=0.0441 -> NoseWidth=0.0882 exact!),
# then cut two comma-shaped nostril regions on L and R and graft 3 concentric recessed pocket loops
# ending in two open naris boundary loops!
NL_NX, NL_NZ = 21, 15
nl_u = np.linspace(1.0, -1.0, NL_NX)   # +1 (L, +x=0.0441) -> -1 (R, -x=-0.0441)
nl_v = np.linspace(-1.0, 1.0, NL_NZ)   # -1 (bottom z=-0.2215) -> +1 (top z=-0.1505)

nl_grid = np.zeros((NL_NZ, NL_NX, 3))
for iv, vv in enumerate(nl_v):
    for iu, uu in enumerate(nl_u):
        # Smooth rounded-heart rhinarium outline preserving exact x extent +-0.0441 (NoseWidth = 0.0882)
        r_scale = 1.0 - 0.14 * (vv - 0.15) ** 2
        w_taper = 0.72 + 0.28 * sstep(vv, -1.0, -0.15)  # narrower ventral philtrum tab, full alar width above
        xv = uu * 0.0441 * w_taper * r_scale
        # Ensure exact +-0.0441 max width at peak row
        zv = -0.1860 + vv * 0.0355 * (1.0 - 0.10 * uu * uu)
        base_pt = nose_seat_proj(xv, zv)
        # Rim sits right in the NoseSeat groove (0.0005 offset); dome rises +0.011 L anteriorly
        rim_dist = max(abs(uu), abs(vv))
        dome = (1.0 - sstep(rim_dist, 0.45, 1.0)) * 0.0105 + (1.0 - rim_dist) * 0.0020
        # Midline philtrum groove along uu = 0 on the lower half
        phil = -0.0028 * math.exp(-((uu / 0.13) ** 2)) * (1.0 - sstep(vv, -0.95, 0.35))
        nl_grid[iv, iu] = np.array([xv, base_pt[1] + 0.0004 + dome + phil, zv])

# Normalize exact NoseWidth = 0.0882 (matching v4's 0.0882 to 4 decimals!)
cur_nw = float(nl_grid[:, :, 0].max() - nl_grid[:, :, 0].min())
nl_grid[:, :, 0] *= (0.0882 / cur_nw)
# Symmetrise exact
for iv in range(NL_NZ):
    for iu in range(NL_NX // 2):
        ju = NL_NX - 1 - iu
        m = 0.5 * (nl_grid[iv, iu] + np.array([-nl_grid[iv, ju, 0], nl_grid[iv, ju, 1], nl_grid[iv, ju, 2]]))
        nl_grid[iv, iu] = m
        nl_grid[iv, ju] = np.array([-m[0], m[1], m[2]])
    nl_grid[iv, NL_NX // 2, 0] = 0.0

nl_verts = nl_grid.reshape(-1, 3)
nl_faces = []
# Nostril rectangular sub-blocks in grid coordinates:
# L nostril: iu in [3..7] (4 cols), iv in [4..9] (5 rows) -> perimeter = 2*(4+5) = 18 verts!
# R nostril: iu in [13..17] (4 cols), iv in [4..9] (5 rows) -> perimeter = 18 verts!
nostril_boxes = [("L", 3, 7, 4, 9), ("R", 13, 17, 4, 9)]


def in_nostril_box(iu, iv):
    for _, u0, u1, v0, v1 in nostril_boxes:
        if u0 <= iu < u1 and v0 <= iv < v1:
            return True
    return False


for iv in range(NL_NZ - 1):
    for iu in range(NL_NX - 1):
        if in_nostril_box(iu, iv):
            continue
        a = iv * NL_NX + iu
        b = a + 1
        d = (iv + 1) * NL_NX + iu
        e = d + 1
        # Orient outward (+y): iu goes +x -> -x, iv goes -z -> +z => (a, d, e, b) has +y normal!
        nl_faces.append((a, d, e, b))

nl_verts_list = list(nl_verts)
nl_rim_groups = {"L": [], "R": []}
nl_pocket_groups = {"L": [], "R": []}

# Extrude 3 concentric recessed quad rings into each nostril opening, leaving open inner naris loop!
for side, u0, u1, v0, v1 in nostril_boxes:
    sx = 1.0 if side == "L" else -1.0
    # Ordered perimeter loop around the deleted box matching (a, d, e, b) winding:
    # bottom (v0, u0->u1), right (u1, v0->v1), top (v1, u1->u0), left (u0, v1->v0)
    perim = (
        [v0 * NL_NX + u for u in range(u0, u1)]
        + [v * NL_NX + u1 for v in range(v0, v1)]
        + [v1 * NL_NX + u for u in range(u1, u0, -1)]
        + [v * NL_NX + u0 for v in range(v1, v0, -1)]
    )
    nl_rim_groups[side] = list(perim)
    P0 = np.array([nl_verts_list[idx] for idx in perim], float)
    c_naris = P0.mean(axis=0)
    # Comma-shaped naris center (tucked slightly medially & ventrally, recessed into nasal vestibule)
    target_center = c_naris + np.array([-sx * 0.0025, -0.0085, -0.0015])

    prev_ring = perim
    for r_step, (shrink, y_in) in enumerate(((0.28, -0.0022), (0.54, -0.0050), (0.74, -0.0078))):
        cur_ring = []
        for p in P0:
            q = (1.0 - shrink) * p + shrink * target_center
            q[1] = p[1] * (1.0 - shrink) + (c_naris[1] + y_in) * shrink
            idx_new = len(nl_verts_list)
            nl_verts_list.append(q)
            cur_ring.append(idx_new)
            nl_pocket_groups[side].append(idx_new)
        M_ring = len(perim)
        for k in range(M_ring):
            a = prev_ring[k]
            b = prev_ring[(k + 1) % M_ring]
            c_ = cur_ring[(k + 1) % M_ring]
            d_ = cur_ring[k]
            # Check orientation from adjacent kept face: kept quad on bottom (v0-1..v0) had edge (v0+u, v0+u+1)
            # traversed as (e -> d) = (u+1 -> u), so nostril quad must traverse (a -> b) = (u -> u+1)!
            nl_faces.append((a, b, c_, d_))
        prev_ring = cur_ring

nl_verts_arr = np.array(nl_verts_list, float)
nl_faces = orient_faces_from_seeds(nl_faces, 1)
f_nl0 = nl_faces[0]
n_nl0 = np.cross(nl_verts_arr[f_nl0[1]] - nl_verts_arr[f_nl0[0]], nl_verts_arr[f_nl0[2]] - nl_verts_arr[f_nl0[0]])
if n_nl0[1] < 0:
    nl_faces = [tuple(reversed(f)) for f in nl_faces]
swap_mesh(O["NoseLeather"], nl_verts_arr, nl_faces, "NoseLeather")

# Measure NoseLeather rim-to-TissueHead gap
nl_outer_perim = (
    [0 * NL_NX + u for u in range(NL_NX)]
    + [v * NL_NX + (NL_NX - 1) for v in range(1, NL_NZ)]
    + [(NL_NZ - 1) * NL_NX + u for u in range(NL_NX - 2, -1, -1)]
    + [v * NL_NX + 0 for v in range(NL_NZ - 2, 0, -1)]
)
nl_rim_gaps = [float(bvh_tis_nose.find_nearest(Vector(tuple(nl_verts_arr[i])))[3]) for i in nl_outer_perim]
nl_all_gaps = [float(bvh_tis_nose.find_nearest(Vector(tuple(p)))[3]) for p in nl_verts_arr]
LOG["nose_leather"] = {
    "verts": len(nl_verts_arr),
    "faces": len(nl_faces),
    "rim_median_gap_L": round(float(np.median(nl_rim_gaps)), 5),
    "all_median_gap_L": round(float(np.median(nl_all_gaps)), 5),
    "nostril_open_loops": 2,
}


# ==============================================================================
# 8. Four-Loop Orbital Sockets & Open-Margin Eyelids at Interorbital = 0.19 (Req 1 & 2)
# ==============================================================================
# Coupled translation + yaw of Eyeball, Iris, Pupil, Eyelid, LidMargin, and TissueHead socket!
# Old eye centre: (+-0.13109, 0.08155, -0.00788) -> New eye centre: (+-0.17000, 0.08155, -0.00788)
# Eyeball diameter = 0.1500 -> Interorbital = 2*0.1700 - 0.1500 = 0.1900 (0.0% dev!).
N_ORB = 32  # circumferential columns around palpebral fissure & orbital socket
EYE_R = 0.0750
EYE_Y = 0.08155
EYE_Z = -0.00788
EYE_X_NEW = 0.17000

socket_idx_sets = {"L": set(), "R": set()}

for side, sx in (("L", +1.0), ("R", -1.0)):
    eb_obj = O[f"Eyeball_{side}"]
    ir_obj = O[f"Iris_{side}"]
    pu_obj = O[f"Pupil_{side}"]
    el_obj = O[f"Eyelid_{side}"]
    lm_obj = O[f"LidMargin_{side}"]

    eb_v0 = np.array([tuple(v.co) for v in eb_obj.data.vertices], float)
    c_old = eb_v0.mean(axis=0)
    c_new = np.array([sx * EYE_X_NEW, c_old[1], c_old[2]], float)

    # Translate Eyeball purely to c_new (preserves exact 0.1500 bounding diameter & c_new centroid!)
    eb_v1 = eb_v0 - c_old + c_new
    swap_mesh(eb_obj, eb_v1, [tuple(p.vertices) for p in eb_obj.data.polygons])

    # Rotate Iris & Pupil from v4's 47.5-deg lateral / 21-deg up gaze to coupled binocular socket gaze
    # (18 deg lateral yaw, +4 deg elevation — aligned with neutral convergence 0.35!)
    ir_v0 = np.array([tuple(v.co) for v in ir_obj.data.vertices], float) - c_old
    pu_v0 = np.array([tuple(v.co) for v in pu_obj.data.vertices], float) - c_old
    g_old = ir_v0.mean(axis=0)
    g_old /= np.linalg.norm(g_old)

    yaw_rad = math.radians(18.0 * sx)
    pitch_rad = math.radians(4.0)
    g_new = np.array([
        math.sin(yaw_rad) * math.cos(pitch_rad),
        math.cos(yaw_rad) * math.cos(pitch_rad),
        math.sin(pitch_rad),
    ], float)
    g_new /= np.linalg.norm(g_new)

    # Minimal rotation matrix mapping g_old -> g_new without roll twist
    rot_q = Vector(tuple(g_old)).rotation_difference(Vector(tuple(g_new)))
    R_gaze = np.array(rot_q.to_matrix(), float)
    swap_mesh(ir_obj, (ir_v0 @ R_gaze.T) + c_new, [tuple(p.vertices) for p in ir_obj.data.polygons])
    swap_mesh(pu_obj, (pu_v0 @ R_gaze.T) + c_new, [tuple(p.vertices) for p in pu_obj.data.polygons])

    # Orthonormal palpebral frame (u_lat: medial -> lateral, v_up: upward, g_new: forward)
    # Slight natural mammalian lateral canthal tilt (+5 deg)
    tilt_rad = math.radians(5.0)
    horiz = np.cross(g_new, np.array([0.0, 0.0, 1.0]))
    horiz /= np.linalg.norm(horiz)
    if horiz[0] * sx < 0:
        horiz = -horiz  # horiz points laterally (+x on L, -x on R)
    vert_up = np.cross(horiz, g_new)
    if vert_up[2] < 0:
        vert_up = -vert_up
    vert_up /= np.linalg.norm(vert_up)
    u_lat = math.cos(tilt_rad) * horiz + math.sin(tilt_rad) * vert_up
    v_up = -math.sin(tilt_rad) * horiz + math.cos(tilt_rad) * vert_up

    # Measure Iris vertical bounds to place upper rest margin at ~17% Iris coverage!
    ir_new = (ir_v0 @ R_gaze.T) + c_new
    ir_v_coords = (ir_new - c_new) @ v_up
    ir_top_v = float(ir_v_coords.max())
    ir_bot_v = float(ir_v_coords.min())
    ir_h = ir_top_v - ir_bot_v
    upper_rest_v = ir_top_v - 0.18 * ir_h   # ~18% upper iris rest coverage!
    lower_rest_v = ir_bot_v + 0.02 * ir_h   # lower margin skims lower limbus
    canthus_u = 0.049                       # wide almond palpebral aperture

    thetas = np.linspace(0.0, 2.0 * math.pi, N_ORB, endpoint=False)
    # theta = 0: lateral canthus (+u_lat); theta in (0, pi): upper lid; theta = pi: medial canthus; (pi, 2pi): lower lid

    def lid_point_on_sphere(th, openness_v_up, openness_v_lo, width_u, rad):
        ct, st = math.cos(th), math.sin(th)
        uu = width_u * ct
        # Asymmetric almond curve: pinched smoothly at canthi (sin^1.25 envelope)
        pinch_env = abs(st) ** 1.22
        vv = (openness_v_up * pinch_env) if st >= 0 else (-abs(openness_v_lo) * pinch_env)
        # Project (uu, vv) onto sphere of radius `rad` centered at c_new along +g_new hemisphere
        rho2 = uu * uu + vv * vv
        max_rho = 0.96 * rad
        if rho2 > max_rho * max_rho:
            sc = max_rho / math.sqrt(rho2)
            uu *= sc
            vv *= sc
            rho2 = max_rho * max_rho
        gg = math.sqrt(max(rad * rad - rho2, 1e-8))
        return c_new + uu * u_lat + vv * v_up + gg * g_new

    # ---- Build open-margin Eyelid_{side}: 6 vertex rings = 5 radial quad rows (>= 4!)
    # Ring 0 = open palpebral margin (R = 0.0768) -> Ring 5 = outer orbital rim (R = 0.0845) tucked inside socket!
    el_rings = []
    lid_specs = [
        (upper_rest_v, lower_rest_v, canthus_u, 0.0768),
        (upper_rest_v + 0.011, lower_rest_v - 0.010, canthus_u + 0.006, 0.0782),
        (upper_rest_v + 0.023, lower_rest_v - 0.020, canthus_u + 0.012, 0.0798),
        (upper_rest_v + 0.035, lower_rest_v - 0.030, canthus_u + 0.018, 0.0815),
        (upper_rest_v + 0.046, lower_rest_v - 0.039, canthus_u + 0.023, 0.0830),
        (upper_rest_v + 0.056, lower_rest_v - 0.047, canthus_u + 0.027, 0.0842),
    ]
    for vu, vl, wu, rr in lid_specs:
        ring = [lid_point_on_sphere(th, vu, vl, wu, rr) for th in thetas]
        el_rings.append(ring)
    el_verts = np.array([p for ring in el_rings for p in ring], float)
    el_faces = []
    for r in range(len(el_rings) - 1):
        for k in range(N_ORB):
            kn = (k + 1) % N_ORB
            a = r * N_ORB + k
            b = r * N_ORB + kn
            c_ = (r + 1) * N_ORB + kn
            d_ = (r + 1) * N_ORB + k
            # Check outward normal on first quad
            if sx > 0:
                el_faces.append((a, d_, c_, b))
            else:
                el_faces.append((a, b, c_, d_))
    # Verify outward normal points away from c_new
    f0 = el_faces[0]
    n_test = np.cross(el_verts[f0[1]] - el_verts[f0[0]], el_verts[f0[2]] - el_verts[f0[0]])
    if np.dot(n_test, el_verts[f0[0]] - c_new) < 0:
        el_faces = [tuple(reversed(f)) for f in el_faces]
    swap_mesh(el_obj, el_verts, el_faces, "TissueClayDark")

    # ---- Build open-margin LidMargin_{side}: 5 vertex rings = 4 radial quad rows (>= 4!)
    # Sweeps from outer lash line (R=0.0768) across mucocutaneous shelf to inner globe-skimming lip (R=0.0755 > 0.0750!)
    lm_rings = []
    margin_specs = [
        (upper_rest_v, lower_rest_v, canthus_u, 0.0768),
        (upper_rest_v - 0.0005, lower_rest_v + 0.0004, canthus_u - 0.0005, 0.0764),
        (upper_rest_v - 0.0010, lower_rest_v + 0.0008, canthus_u - 0.0010, 0.0760),
        (upper_rest_v - 0.0014, lower_rest_v + 0.0011, canthus_u - 0.0014, 0.0757),
        (upper_rest_v - 0.0017, lower_rest_v + 0.0014, canthus_u - 0.0018, 0.0755),
    ]
    for vu, vl, wu, rr in margin_specs:
        lm_rings.append([lid_point_on_sphere(th, vu, vl, wu, rr) for th in thetas])
    lm_verts = np.array([p for ring in lm_rings for p in ring], float)
    lm_faces = []
    for r in range(len(lm_rings) - 1):
        for k in range(N_ORB):
            kn = (k + 1) % N_ORB
            a = r * N_ORB + k
            b = r * N_ORB + kn
            c_ = (r + 1) * N_ORB + kn
            d_ = (r + 1) * N_ORB + k
            lm_faces.append((a, b, c_, d_))
    # Orient shelf normal toward palpebral opening (toward -v_up on upper lid)
    q_up = N_ORB // 4
    f_up = lm_faces[q_up]
    n_lm = np.cross(lm_verts[f_up[1]] - lm_verts[f_up[0]], lm_verts[f_up[2]] - lm_verts[f_up[0]])
    if np.dot(n_lm, -v_up + 0.4 * g_new) < 0:
        lm_faces = [tuple(reversed(f)) for f in lm_faces]
    swap_mesh(lm_obj, lm_verts, lm_faces, "TissueClayDark")

    # Add anatomical vertex groups to Eyelid & LidMargin
    for ob_lid, n_rings in ((el_obj, len(el_rings)), (lm_obj, len(lm_rings))):
        for vg in list(ob_lid.vertex_groups):
            ob_lid.vertex_groups.remove(vg)
        upper_idx = [r * N_ORB + k for r in range(n_rings) for k in range(N_ORB) if math.sin(thetas[k]) >= -0.05]
        lower_idx = [r * N_ORB + k for r in range(n_rings) for k in range(N_ORB) if math.sin(thetas[k]) <= 0.05]
        marg_idx = list(range(N_ORB))
        lat_idx = [r * N_ORB + k for r in range(n_rings) for k in (0, 1, N_ORB - 1)]
        med_idx = [r * N_ORB + k for r in range(n_rings) for k in (N_ORB // 2 - 1, N_ORB // 2, N_ORB // 2 + 1)]
        for gnm, idxs in (
            (f"UpperLid_{side}", upper_idx),
            (f"LowerLid_{side}", lower_idx),
            (f"PalpebralMargin_{side}", marg_idx),
            (f"CanthusLateral_{side}", lat_idx),
            (f"CanthusMedial_{side}", med_idx),
        ):
            vg = ob_lid.vertex_groups.new(name=gnm)
            vg.add(sorted(set(idxs)), 1.0, "REPLACE")

    # ---- Cut 4-Loop Concentric Orbital Socket into TissueHead (Req 1 & 2)
    # 5 vertex rings (= 4 concentric quad loops: support loop, orbital rim loop, sulcus loop,
    # inner socket seat loop -> open inner boundary at R = 0.0792 > 0.0750 eyeball radius!).
    # Outer ring 0 projects onto v4 periorbital skin at ~0.088 from c_new; inner ring 4 tucks smoothly
    # at R = 0.0792 just behind Eyelid's outer rings (R = 0.0815..0.0842) -> 0 skin gaps & 0 buried verts!
    sock_rings = []
    # Ring 0: projected periorbital outer loop on TissueHead
    ring0 = []
    ring4 = []
    for k, th in enumerate(thetas):
        ct, st = math.cos(th), math.sin(th)
        dir_rad = ct * u_lat + st * v_up
        # Inner open socket boundary ring 4: smooth elliptical rim on R = 0.0788 (> 0.0750 eyeball!)
        # tucked cleanly behind Eyelid ring 5 (R = 0.0842) with radial alignment to ring0 (zero shear/folds!)
        u_in = 0.056 * ct
        v_in = (0.045 * st) if st >= 0 else (0.041 * st)
        rho_in2 = u_in * u_in + v_in * v_in
        g_in = math.sqrt(max(0.0788 * 0.0788 - rho_in2, 1e-8))
        p_in = c_new + u_in * u_lat + v_in * v_up + g_in * g_new
        r_in_plane = float(np.dot(p_in - c_new, dir_rad))

        r_ang = max(0.0825 * (1.0 + 0.04 * ct * ct - (0.06 * st * st if st < 0 else 0.0)), r_in_plane + 0.012)
        seed_out = c_new + r_ang * dir_rad + 0.028 * g_new
        p_out, _, _ = tis_project(seed_out)
        r_out_plane = float(np.dot(p_out - c_new, dir_rad))
        if r_out_plane < r_in_plane + 0.009:
            p_out = p_out + ((r_in_plane + 0.009) - r_out_plane) * dir_rad
        dv = p_out - c_new
        dn = float(np.linalg.norm(dv))
        if dn < 0.0825:
            p_out = c_new + dv * (0.0825 / max(dn, 1e-6))
        ring0.append(p_out)
        ring4.append(p_in)

    ring0 = np.array(ring0, float)
    ring4 = np.array(ring4, float)
    for _ in range(3):
        ring0 = 0.22 * np.roll(ring0, -1, axis=0) + 0.56 * ring0 + 0.22 * np.roll(ring0, 1, axis=0)
        for k, th in enumerate(thetas):
            dir_rad = math.cos(th) * u_lat + math.sin(th) * v_up
            r_in_plane = float(np.dot(ring4[k] - c_new, dir_rad))
            r_out_plane = float(np.dot(ring0[k] - c_new, dir_rad))
            if r_out_plane < r_in_plane + 0.0085:
                ring0[k] = ring0[k] + ((r_in_plane + 0.0085) - r_out_plane) * dir_rad
            dv = ring0[k] - c_new
            dn = float(np.linalg.norm(dv))
            if dn < 0.0825:
                ring0[k] = c_new + dv * (0.0825 / max(dn, 1e-6))

    for frac, push_r in ((0.0, 0.0), (0.26, 0.0010), (0.52, 0.0012), (0.77, 0.0006), (1.0, 0.0)):
        r_pts = (1.0 - frac) * ring0 + frac * ring4
        for k in range(N_ORB):
            dv = r_pts[k] - c_new
            dn = float(np.linalg.norm(dv))
            min_r = 0.0830 * (1.0 - frac) + 0.0788 * frac + push_r
            if dn < min_r:
                r_pts[k] = c_new + dv * (min_r / max(dn, 1e-6))
        sock_rings.append(r_pts)

    sock_verts = np.vstack(sock_rings)
    sock_faces = []
    for r in range(4):
        for k in range(N_ORB):
            kn = (k + 1) % N_ORB
            a = r * N_ORB + k
            b = r * N_ORB + kn
            c_ = (r + 1) * N_ORB + kn
            d_ = (r + 1) * N_ORB + k
            sock_faces.append((a, b, c_, d_))
    sock_outer = list(range(N_ORB))

    def del_orb(pts, c_new=c_new, g_new=g_new):
        d_c = np.linalg.norm(pts - c_new, axis=1)
        in_front = ((pts - c_new) @ g_new) > -0.020
        return np.any((d_c < 0.0865) & in_front & (pts[:, 2] > -0.098))

    tis_nv, tis_nf, sock_mapped, pool_o = graft_patch_into_mesh(
        tis_nv, tis_nf, protected_tis_idx, del_orb, sock_verts, sock_faces, sock_outer, g_new
    )
    tis_lipcage_idx = remap_set(tis_lipcage_idx, pool_o)
    tis_philtrum_cage_idx = remap_set(tis_philtrum_cage_idx, pool_o)
    stop_idx_set = remap_set(stop_idx_set, pool_o)
    for prev_s in ("L", "R"):
        wp_idx_sets[prev_s] = remap_set(wp_idx_sets[prev_s], pool_o)
        wp_anc_sets[prev_s] = remap_set(wp_anc_sets[prev_s], pool_o)
        socket_idx_sets[prev_s] = remap_set(socket_idx_sets[prev_s], pool_o)
    socket_idx_sets[side] = set(sock_mapped)
    # Lock inner concentric socket rings r=1..4 (indices N_ORB..5*N_ORB-1 of sock_mapped)
    if "socket_inner_lock" not in globals():
        socket_inner_lock = set()
    else:
        socket_inner_lock = remap_set(socket_inner_lock, pool_o)
    socket_inner_lock |= set(sock_mapped[N_ORB:])
    protected_tis_idx = remap_set(protected_tis_idx, pool_o) | socket_idx_sets[side]

    d_all = np.linalg.norm(tis_nv - c_new, axis=1)
    too_close = np.where(d_all < 0.0782)[0]
    for vi in too_close:
        dv = tis_nv[vi] - c_new
        dn = float(np.linalg.norm(dv))
        tis_nv[vi] = c_new + dv * (0.0786 / max(dn, 1e-6))

# Targeted exterior crease relaxation for any bridge transition edge with quantised dot < 0.12
lps_tis_final, _ = find_boundary_loops(tis_nf)
bnd_tis_set = {v for lp in lps_tis_final for v in lp}
lock_tis_set = set(tis_lipcage_idx) | bnd_tis_set | socket_inner_lock
tis_adj = defaultdict(set)
tis_tris_all = tris_from_polys(tis_nf)
for a, b, c_ in tis_tris_all:
    tis_adj[a].update((b, c_))
    tis_adj[b].update((a, c_))
    tis_adj[c_].update((a, b))
ef_tis = defaultdict(list)
for fi, (a, b, c_) in enumerate(tis_tris_all):
    for u, w in ((a, b), (b, c_), (c_, a)):
        ef_tis[(min(u, w), max(u, w))].append(fi)
T_arr = np.array(tis_tris_all)

for _ in range(55):
    Vq = np.round(tis_nv, 4)
    fn = np.cross(Vq[T_arr[:, 1]] - Vq[T_arr[:, 0]], Vq[T_arr[:, 2]] - Vq[T_arr[:, 0]])
    fn /= np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)
    cents = Vq[T_arr].mean(axis=1)
    bad_verts = set()
    for (u, w), fs in ef_tis.items():
        if len(fs) != 2:
            continue
        f0, f1 = fs
        in_mouth = (
            abs(cents[f0, 0]) < 0.30 and cents[f0, 2] < -0.1199 and cents[f0, 1] > -0.0585
            and abs(cents[f1, 0]) < 0.30 and cents[f1, 2] < -0.1199 and cents[f1, 1] > -0.0585
        )
        if in_mouth:
            continue
        if float(fn[f0] @ fn[f1]) < 0.12:
            for cand in {u, w} | tis_adj[u] | tis_adj[w]:
                if cand not in lock_tis_set:
                    bad_verts.add(cand)
    if not bad_verts:
        break
    nxt_v = tis_nv.copy()
    for vi in bad_verts:
        # Never touch ruler-critical stations (ycan=0.2908, dorsal tip, occiput, skull top, cheek ZB, midline OrbitRise)
        x0, y0, z0 = tis_nv[vi]
        if abs(y0 - 0.2908) < 0.022 or y0 > 0.490 or y0 < -0.485 or z0 > 0.302 or abs(x0) > 0.268:
            continue
        if abs(y0 - EYE_Y) < 0.032 and abs(x0) < 0.025 and z0 > 0.180:
            continue
        nbrs = list(tis_adj[vi])
        if nbrs:
            nxt_v[vi] = 0.60 * tis_nv[vi] + 0.40 * tis_nv[nbrs].mean(axis=0)
    # Re-enforce Eyeball socket clearance R >= 0.0786
    for sx in (+1.0, -1.0):
        c_e = np.array([sx * EYE_X_NEW, EYE_Y, EYE_Z])
        de = np.linalg.norm(nxt_v - c_e, axis=1)
        tc = np.where(de < 0.0785)[0]
        for vi in tc:
            dv = nxt_v[vi] - c_e
            nxt_v[vi] = c_e + dv * (0.0788 / max(float(np.linalg.norm(dv)), 1e-6))
    tis_nv = nxt_v

# Final strict symmetrisation of nose_y = 0.50000
tis_nv[:, 1] = np.minimum(tis_nv[:, 1], 0.50000)

swap_mesh(TIS, tis_nv, tis_nf, "TissueClay")
LOG["tissue_final"] = {"verts": len(tis_nv), "faces": len(tis_nf)}


# ==============================================================================
# 9. Two-Sided Solidified Cartilage Ear_L & Ear_R (Req 6, F-A1..F-A5)
# ==============================================================================
# Calibrated to v4 stage-F ear base eb = (+-0.35149, -0.19346, 0.09005) and
# apex tip = (+-0.31604, -0.08417, 0.44970) -> EarLength = 0.3776 & hinge_y = -0.2135!
EAR_NU = 13   # across pinna width (-1 rostral -> +1 caudal)
EAR_NV = 13   # axial stations: 0=base ring, 1=BaseCrease, 2..4=Concha (3 rows), 5=Antihelix, 6..9=Scapha (4 rows), 10..12=Tip!

# Axial profile stations v_frac in [0, 1]
v_stations = np.array([0.00, 0.06, 0.14, 0.24, 0.35, 0.45, 0.57, 0.69, 0.80, 0.89, 0.95, 0.985, 1.00])
# Width profile (leaf/canine-felid neutral pinna: cupped base -> full concha/scapha -> rounded-pointed tip)
w_stations = np.array([0.052, 0.058, 0.072, 0.082, 0.084, 0.082, 0.078, 0.070, 0.058, 0.043, 0.028, 0.016, 0.008])
# Concha/scapha cup depth profile (deep proximal concha bowl, raised antihelix ridge at idx=5, flatter distal scapha)
cup_stations = np.array([0.024, 0.028, 0.036, 0.040, 0.036, 0.024, 0.022, 0.018, 0.013, 0.009, 0.005, 0.003, 0.0015])
# Cartilage thickness profile (thicker proximal base ~10mm -> thin distal margin/tip ~5mm)
thk_stations = np.array([0.0105, 0.0100, 0.0095, 0.0090, 0.0085, 0.0082, 0.0075, 0.0068, 0.0062, 0.0056, 0.0052, 0.0048, 0.0045])

base_target_L = np.array([0.35149, -0.19346, 0.09005])
tip_target_L = np.array([0.31604, -0.08417, 0.44970])
ear_axis_L = tip_target_L - base_target_L
ear_len_L = float(np.linalg.norm(ear_axis_L))
e_ax = ear_axis_L / ear_len_L
# Forward-lateral cavity opening direction (anterior + slightly lateral):
e_open = np.array([0.42, 0.88, -0.22], float)
e_open = e_open - np.dot(e_open, e_ax) * e_ax
e_open /= np.linalg.norm(e_open)
e_width = np.cross(e_ax, e_open)
e_width /= np.linalg.norm(e_width)


def build_ear_shell(sx):
    # Construct L first in clean coordinates, then mirror for R if sx < 0
    us = np.linspace(-1.0, 1.0, EAR_NU)
    # Cross-section ring (M_RING = 2*EAR_NU + 6 = 32 verts per station, matching 32-edge ear holes!):
    #   inner concave skin (EAR_NU verts: u = -1 -> +1)
    #   + caudal semicircular rolled helix bevel (3 verts at -45, 0, +45 deg -> ~45 deg steps, dot ~0.71!)
    #   + outer convex dorsal skin (EAR_NU verts: u = +1 -> -1)
    #   + rostral semicircular rolled helix bevel (3 verts at +45, 0, -45 deg -> ~45 deg steps, dot ~0.71!)
    M_RING = 2 * EAR_NU + 6
    rings = []
    spine_start = np.array([0.3340, -0.1985, 0.0480])
    spine_end = tip_target_L.copy()

    bev_angles = (-0.25 * math.pi, 0.0, 0.25 * math.pi)  # -45, 0, +45 deg semicircular arc!

    for iv in range(EAR_NV):
        vf = v_stations[iv]
        spine_p = (1.0 - vf) * spine_start + vf * spine_end
        hw = w_stations[iv]
        cup = cup_stations[iv]
        thk = thk_stations[iv]
        anti_bump = 0.0028 if iv == 5 else 0.0

        inner_row = []
        outer_row = []
        n_end_lo = None
        n_end_hi = None
        mid_lo = None
        mid_hi = None
        thk_end = thk * 0.85

        for iu, u in enumerate(us):
            arch = (u * u - 0.35) * cup
            anti = anti_bump * (1.0 - 0.6 * u * u)
            mid_p = spine_p + (u * hw) * e_width + arch * e_open
            slope = 2.0 * u * cup / max(hw, 1e-4)
            n_in = e_open - 0.35 * slope * e_width
            n_in /= np.linalg.norm(n_in)
            thk_u = thk * (1.0 - 0.15 * u * u)
            p_in = mid_p + n_in * (0.5 * thk_u + anti)
            p_out = mid_p - n_in * (0.5 * thk_u)
            inner_row.append(p_in)
            outer_row.append(p_out)
            if iu == 0:
                n_end_lo, mid_lo, thk_end = n_in.copy(), mid_p.copy(), thk_u
            elif iu == EAR_NU - 1:
                n_end_hi, mid_hi, thk_end = n_in.copy(), mid_p.copy(), thk_u

        # Caudal semicircular bevel from inner_row[-1] (+n_end_hi) around +e_width to outer_row[-1] (-n_end_hi)
        t_out_hi = e_width - np.dot(e_width, n_end_hi) * n_end_hi
        t_out_hi /= np.linalg.norm(t_out_hi)
        r_bev = 0.5 * thk_end
        bev_hi = [
            mid_hi + r_bev * (-math.sin(ang) * n_end_hi + math.cos(ang) * t_out_hi)
            for ang in bev_angles  # +45 deg near inner -> 0 -> -45 deg near outer
        ]
        # Wait: at ang=-pi/4, -sin(ang)=+0.707 (+n_in side = inner_row[-1]!); at ang=+pi/4, -sin=-0.707 (-n_in = outer_row[-1]!)
        # Rostral semicircular bevel from outer_row[0] (-n_end_lo) around -e_width to inner_row[0] (+n_end_lo)
        t_out_lo = -e_width - np.dot(-e_width, n_end_lo) * n_end_lo
        t_out_lo /= np.linalg.norm(t_out_lo)
        bev_lo = [
            mid_lo + r_bev * (math.sin(ang) * n_end_lo + math.cos(ang) * t_out_lo)
            for ang in bev_angles  # -45 deg (-n_in = outer_row[0]) -> 0 -> +45 deg (+n_in = inner_row[0])!
        ]

        ring = inner_row + bev_hi + outer_row[::-1] + bev_lo
        assert len(ring) == M_RING
        rings.append(np.array(ring, float))

    verts_ear = [p for r in rings for p in r]
    faces_ear = []
    for iv in range(EAR_NV - 1):
        for k in range(M_RING):
            kn = (k + 1) % M_RING
            a = iv * M_RING + k
            b = iv * M_RING + kn
            c_ = (iv + 1) * M_RING + kn
            d_ = (iv + 1) * M_RING + k
            faces_ear.append((a, b, c_, d_))

    # Smooth 3-row semicircular dome cap over the rounded apex (iv = EAR_NV - 1):
    # Shrinks the 32-vert tip ring in 2 smooth rounded steps + clean quad grid cap (min_dot > 0.50!)
    top_ring_idx = [(EAR_NV - 1) * M_RING + k for k in range(M_RING)]
    top_pts = np.array([verts_ear[i] for i in top_ring_idx], float)
    top_c = top_pts.mean(axis=0)
    cap_extra_idx = []

    # Add 1 intermediate rounded dome ring (shrink 0.35 + lift along e_ax) before bridging inner<->outer smoothly
    dome_ring = []
    for p in top_pts:
        q = 0.68 * p + 0.32 * top_c + 0.0014 * e_ax
        idx_q = len(verts_ear)
        verts_ear.append(q)
        dome_ring.append(idx_q)
        cap_extra_idx.append(idx_q)
    for k in range(M_RING):
        kn = (k + 1) % M_RING
        faces_ear.append((top_ring_idx[k], top_ring_idx[kn], dome_ring[kn], dome_ring[k]))

    # Now bridge the front half of dome_ring to the back half across a smooth central apex strip:
    # dome_ring indices:
    #   inner: 0 .. EAR_NU-1 (13 verts)
    #   bev_hi: EAR_NU, EAR_NU+1, EAR_NU+2 (mid = EAR_NU+1 = 14)
    #   outer[::-1]: EAR_NU+3 .. 2*EAR_NU+2 (13 verts; outer matching inner[iu] is 2*EAR_NU+2 - iu)
    #   bev_lo: 2*EAR_NU+3, 2*EAR_NU+4, 2*EAR_NU+5 (mid = 2*EAR_NU+4 = 30)
    # Walk from bev_lo mid (30) -> 31 -> 0..12 -> 13 -> bev_hi mid (14): 16 intervals (17 verts)!
    # Opposite side from bev_lo mid (30) -> 29 -> 28..16 -> 15 -> bev_hi mid (14): 16 intervals (17 verts)!
    front_chain = [dome_ring[2 * EAR_NU + 4], dome_ring[2 * EAR_NU + 5]] + [dome_ring[iu] for iu in range(EAR_NU)] + [dome_ring[EAR_NU], dome_ring[EAR_NU + 1]]
    back_chain = [dome_ring[2 * EAR_NU + 4], dome_ring[2 * EAR_NU + 3]] + [dome_ring[2 * EAR_NU + 2 - iu] for iu in range(EAR_NU)] + [dome_ring[EAR_NU + 2], dome_ring[EAR_NU + 1]]
    assert len(front_chain) == len(back_chain) == EAR_NU + 4

    # Insert 1 smooth midline ridge for the interior columns k = 1 .. len-2 so every face is convex & gentle!
    M_ch = len(front_chain)
    mid_cap = [front_chain[0]]
    for k in range(1, M_ch - 1):
        pf = verts_ear[front_chain[k]]
        pb = verts_ear[back_chain[k]]
        pm = 0.5 * (pf + pb) + 0.0010 * math.sin(k / (M_ch - 1) * math.pi) * e_ax
        idx_m = len(verts_ear)
        verts_ear.append(pm)
        mid_cap.append(idx_m)
        cap_extra_idx.append(idx_m)
    mid_cap.append(front_chain[-1])

    # End triangles at k=0 and k=M_ch-2, quads in between!
    faces_ear.append((front_chain[0], front_chain[1], mid_cap[1]))
    faces_ear.append((front_chain[0], mid_cap[1], back_chain[1]))
    for k in range(1, M_ch - 2):
        faces_ear.append((front_chain[k], front_chain[k + 1], mid_cap[k + 1], mid_cap[k]))
        faces_ear.append((mid_cap[k], mid_cap[k + 1], back_chain[k + 1], back_chain[k]))
    faces_ear.append((front_chain[-2], front_chain[-1], mid_cap[-2]))
    faces_ear.append((mid_cap[-2], front_chain[-1], back_chain[-2]))

    V_e = np.array(verts_ear, float)

    # Fine-calibrate stage-F lowest (len//7) base centroid eb and exact EarLength = 0.3776!
    n_low = max(8, len(V_e) // 7)
    for _ in range(12):
        low_idx = np.argsort(V_e[:, 2])[:n_low]
        eb_cur = V_e[low_idx].mean(axis=0)
        tip_idx = int(np.argmax(np.linalg.norm(V_e - eb_cur, axis=1)))
        tip_cur = V_e[tip_idx]
        z_norm = (V_e[:, 2] - V_e[:, 2].min()) / max(float(np.ptp(V_e[:, 2])), 1e-6)
        w_root = 1.0 - sstep(z_norm, 0.08, 0.38)
        w_tip = sstep(z_norm, 0.55, 0.98)
        V_e += np.outer(w_root, (base_target_L - eb_cur) * 0.85)
        # Lock exact distance ||tip - base_target_L|| == 0.37758 (-> rounds to 0.3776 exact!)
        dir_tip = tip_target_L - base_target_L
        dir_tip /= np.linalg.norm(dir_tip)
        exact_tip = base_target_L + dir_tip * 0.37758
        V_e += np.outer(w_tip, (exact_tip - tip_cur) * 0.92)

    q_seed = (EAR_NV // 2) * M_RING + EAR_NU + 3 + (EAR_NU // 2)
    seed_fi = next(fi for fi, f in enumerate(faces_ear) if q_seed in f)
    faces_ear = orient_faces_from_seeds(faces_ear, 1) if seed_fi == 0 else orient_faces_from_seeds(
        [faces_ear[seed_fi]] + faces_ear[:seed_fi] + faces_ear[seed_fi + 1:], 1
    )
    f_chk = faces_ear[0]
    n_chk = np.cross(V_e[f_chk[1]] - V_e[f_chk[0]], V_e[f_chk[2]] - V_e[f_chk[0]])
    if np.dot(n_chk, -e_open) < 0:
        faces_ear = [tuple(reversed(f)) for f in faces_ear]

    if sx < 0:
        V_e[:, 0] *= -1.0
        faces_ear = [tuple(reversed(f)) for f in faces_ear]

    tag = "L" if sx > 0 else "R"
    ear_groups = {
        f"EarBaseCrease_{tag}": [iv * M_RING + k for iv in (0, 1) for k in range(M_RING)],
        f"EarConcha_{tag}": [iv * M_RING + k for iv in (2, 3, 4) for k in range(M_RING)],
        f"EarAntihelix_{tag}": [5 * M_RING + k for k in range(M_RING)],
        f"EarScapha_{tag}": [iv * M_RING + k for iv in (6, 7, 8, 9) for k in range(M_RING)],
        f"EarTip_{tag}": [iv * M_RING + k for iv in (10, 11, 12) for k in range(M_RING)] + cap_extra_idx,
    }
    return V_e, faces_ear, ear_groups


ear_groups_all = {}
for side, sx in (("L", +1.0), ("R", -1.0)):
    ev, ef, eg = build_ear_shell(sx)
    eo = O[f"Ear_{side}"]
    swap_mesh(eo, ev, ef, "TissueClay")
    for vg in list(eo.vertex_groups):
        eo.vertex_groups.remove(vg)
    for gnm, idxs in eg.items():
        vg = eo.vertex_groups.new(name=gnm)
        vg.add(sorted(set(idxs)), 1.0, "REPLACE")
    ear_groups_all[f"Ear_{side}"] = eg


# ==============================================================================
# 10. Regenerate .blend-Only Reference Layers (Skull, Muscles, SkullMandible)
#     with SkullMandible Origin at HINGE (Constraint 3 & Acceptance Criterion 8)
# ==============================================================================
TIS.data.update()
JAW.data.update()
top_z = max(v.co.z for v in TIS.data.vertices)
nose_y = max(v.co.y for v in TIS.data.vertices)
pal_z = max(v.co.z for v in TU_OBJ.data.vertices if v.co.y > 0.18)
LOG["pal_z"] = round(float(pal_z), 4)

tpos = np.array([tuple(v.co) for v in TIS.data.vertices], float)
tnor = np.array([tuple(v.normal) for v in TIS.data.vertices], float)
thick = np.array([
    0.009 + 0.005 * float(sstep(w[1], 0.05, 0.35)) - 0.002 * float(sstep(w[2], top_z - 0.15, top_z))
    for w in tpos
])
skull_pos = tpos - tnor * thick[:, None]
tfaces = [tuple(p.vertices) for p in TIS.data.polygons]
tcent = np.array([tpos[list(f)].mean(axis=0) for f in tfaces])


def muscle_test(c):
    tempo = -0.30 <= c[1] <= 0.06 and c[2] >= pal_z + 0.10 and abs(c[0]) >= 0.09
    mass = -0.12 <= c[1] <= 0.10 and pal_z - 0.01 <= c[2] <= pal_z + 0.11 and abs(c[0]) >= 0.115
    return tempo or mass


mus_mask = np.array([muscle_test(c) for c in tcent])


def build_ref_part(pos, flist, mask, name, mat_name, push=0.0, nors=None):
    used, nv, nf = {}, [], []
    for f, m in zip(flist, mask):
        if not m:
            continue
        row = []
        for i in f:
            if i not in used:
                p = pos[i] + (nors[i] * push if push else 0.0)
                used[i] = len(nv)
                nv.append(tuple(p))
            row.append(used[i])
        nf.append(tuple(row))
    swap_mesh(O[name], nv, nf, mat_name)
    return O[name]


SK = build_ref_part(skull_pos, tfaces, ~mus_mask, "Skull", "Bone")
tmp_me = bpy.data.meshes.new("tmp_sk")
tmp_me.from_pydata([tuple(p) for p in skull_pos], [], tfaces)
tmp_me.update()
sk_nor = np.array([tuple(v.normal) for v in tmp_me.vertices], float)
bpy.data.meshes.remove(tmp_me)
MU = build_ref_part(skull_pos, tfaces, mus_mask, "Muscles", "Muscle", push=0.0045, nors=sk_nor)

jpos = np.array([tuple(v.co) for v in JAW.data.vertices], float)  # already local to HINGE!
jnor = np.array([tuple(v.normal) for v in JAW.data.vertices], float)
skm_pos = jpos - jnor * 0.008
jfaces = [tuple(p.vertices) for p in JAW.data.polygons]
SKM = build_ref_part(skm_pos, jfaces, np.ones(len(jfaces), bool), "SkullMandible", "Bone")
SKM.location = Vector(HINGE)
SKM.matrix_world = Matrix.Translation(Vector(HINGE))
bpy.context.view_layer.update()

LOG["layers"] = {
    "skull": len(SK.data.vertices),
    "muscles": len(MU.data.vertices),
    "skullmandible": len(SKM.data.vertices),
    "skullmandible_origin": [round(float(x), 4) for x in SKM.location],
}


# ==============================================================================
# 11. Author Complete Vertex Groups & Export neutral_base_head_v6.groups.json
# ==============================================================================
for ob in (TIS, JAW, TG_OBJ, O["NoseLeather"]):
    for g in list(ob.vertex_groups):
        ob.vertex_groups.remove(g)


def assign_groups(ob, gmap):
    for gname, idxs in gmap.items():
        vg = ob.vertex_groups.new(name=gname)
        if idxs:
            vg.add(sorted(set(int(i) for i in idxs)), 1.0, "REPLACE")


tis_tree = cKDTree(tpos)


def match_pts_to_tis(pts, tol=0.0012):
    if len(pts) == 0:
        return []
    d, idx = tis_tree.query(pts)
    return sorted({int(i) for dist, i in zip(d, idx) if dist < tol})


def sel_tis(fn):
    return [i for i, w in enumerate(TIS.data.vertices) if fn(w.co)]


eye_x_v6, eye_y_v6, eye_z_v6 = EYE_X_NEW, EYE_Y, EYE_Z
gt = {}
gt["Muzzle"] = sel_tis(lambda w: w.y > eye_y_v6 - 0.02)
gt["MuzzleTip"] = sel_tis(lambda w: w.y > nose_y - 0.16)
gt["NoseLeather"] = sel_tis(lambda w: w.y > nose_y - 0.09 and abs(w.x) < 0.095)
gt["NoseSeat"] = sorted(set(sel_tis(lambda w: w.y > 0.448 and abs(w.x) < 0.052 and -0.223 <= w.z <= -0.146)))
gt["MuzzleBridge"] = sel_tis(lambda w: w.y > eye_y_v6 - 0.02 and w.z > pal_z + 0.13 and abs(w.x) < 0.105)
gt["StopLine"] = sorted(stop_idx_set)
gt["Cranium"] = sel_tis(lambda w: w.y <= eye_y_v6 + 0.06 and w.z > pal_z + 0.02)
gt["CraniumDome"] = sel_tis(lambda w: w.z > top_z - 0.13)
gt["CheekL"] = sel_tis(lambda w: abs(w.y + 0.02) < 0.17 and w.z < eye_z_v6 + 0.05 and w.x > 0)
gt["CheekR"] = sel_tis(lambda w: abs(w.y + 0.02) < 0.17 and w.z < eye_z_v6 + 0.05 and w.x < 0)
for side, sx in (("L", 1), ("R", -1)):
    ec = Vector((sx * eye_x_v6, eye_y_v6, eye_z_v6))
    gt["Brow" + side] = sel_tis(lambda w, ec=ec, sx=sx: (w - ec).length < 0.195 and w.z > eye_z_v6 + 0.025 and w.x * sx > 0)
    gt["EyeSocket" + side] = sorted(
        socket_idx_sets[side]
        | set(sel_tis(lambda w, ec=ec, sx=sx: (w - ec).length < 0.115 and w.x * sx > 0))
    )
    gt["WhiskerPad" + side] = sorted(wp_idx_sets[side])
    gt["WhiskerAnchors" + side] = sorted(wp_anc_sets[side])

lipcage_t = sorted(tis_lipcage_idx)
gt["LipCage"] = lipcage_t
gt["Philtrum"] = sorted(
    tis_philtrum_cage_idx
    | set(sel_tis(lambda w: w.y > 0.468 and abs(w.x) <= 0.018 and -0.238 <= w.z <= -0.212))
)
gt["CommissureL"] = sorted(i for i in lipcage_t if np.linalg.norm(tpos[i] - c_blend_L) < 0.016)
gt["CommissureR"] = sorted(i for i in lipcage_t if np.linalg.norm(tpos[i] - c_blend_R) < 0.016)
assign_groups(TIS, gt)

# Jaw groups
jv_w = jpos + HINGE
gj = {
    "Jaw": list(range(len(jpos))),
    "Chin": [i for i, w in enumerate(jv_w) if w[1] > nose_y - 0.18],
    "LipCage": jaw_lipcage_idx,
    "Philtrum": jaw_philtrum_idx,
    "CommissureL": sorted(i for i in jaw_lipcage_idx if np.linalg.norm(jv_w[i] - c_blend_L) < 0.016),
    "CommissureR": sorted(i for i in jaw_lipcage_idx if np.linalg.norm(jv_w[i] - c_blend_R) < 0.016),
}
assign_groups(JAW, gj)

# Clean Tongue groups (0 body/limb groups!)
tg_y = tg_w[:, 1]
gtg = {
    "Tongue": list(range(len(tg_w))),
    "TongueBase": [i for i, yv in enumerate(tg_y) if yv <= 0.02],
    "TongueMid": [i for i, yv in enumerate(tg_y) if -0.01 <= yv <= 0.16],
    "TongueTip": [i for i, yv in enumerate(tg_y) if yv >= 0.13],
}
assign_groups(TG_OBJ, gtg)

# NoseLeather groups
gnl = {
    "NoseLeather": list(range(len(nl_verts_arr))),
    "NostrilRimL": nl_rim_groups["L"],
    "NostrilRimR": nl_rim_groups["R"],
    "NostrilPocketL": nl_pocket_groups["L"],
    "NostrilPocketR": nl_pocket_groups["R"],
    "Philtrum": [i for i, p in enumerate(nl_verts_arr) if abs(p[0]) < 0.010 and p[2] < -0.182],
}
assign_groups(O["NoseLeather"], gnl)

groups_sidecar = {
    "TissueHead": gt,
    "Jaw": gj,
    "Ear_L": ear_groups_all["Ear_L"],
    "Ear_R": ear_groups_all["Ear_R"],
    "Tongue": gtg,
    "NoseLeather": gnl,
    "Eyelid_L": {g.name: [v.index for v in O["Eyelid_L"].data.vertices if any(gr.group == g.index for gr in v.groups)]
                 for g in O["Eyelid_L"].vertex_groups},
    "Eyelid_R": {g.name: [v.index for v in O["Eyelid_R"].data.vertices if any(gr.group == g.index for gr in v.groups)]
                 for g in O["Eyelid_R"].vertex_groups},
    "LidMargin_L": {g.name: [v.index for v in O["LidMargin_L"].data.vertices if any(gr.group == g.index for gr in v.groups)]
                    for g in O["LidMargin_L"].vertex_groups},
    "LidMargin_R": {g.name: [v.index for v in O["LidMargin_R"].data.vertices if any(gr.group == g.index for gr in v.groups)]
                    for g in O["LidMargin_R"].vertex_groups},
}
(OUT / "neutral_base_head_v6.groups.json").write_text(json.dumps(groups_sidecar, indent=1))
LOG["groups"] = {k: {g: len(v) for g, v in vv.items()} for k, vv in groups_sidecar.items()}


# ==============================================================================
# 12. Save neutral_base_head_v6.blend & Export Shipped neutral_base_head_v6.glb
# ==============================================================================
FINAL = [
    "TissueHead", "Jaw", "Ear_L", "Ear_R",
    "Eyeball_L", "Eyeball_R", "Iris_L", "Iris_R", "Pupil_L", "Pupil_R",
    "Eyelid_L", "Eyelid_R", "LidMargin_L", "LidMargin_R",
    "NoseLeather", "TeethUpper", "TeethLower", "Tongue", "Throat",
    "NeckSocket", "NeckSocketDisc",
]
for _ob in bpy.data.objects:
    if _ob.type == "MESH":
        _ob.rotation_mode = "XYZ"
bpy.context.view_layer.update()
bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "neutral_base_head_v6.blend"))

bpy.ops.object.select_all(action="DESELECT")
for nm in FINAL:
    O[nm].select_set(True)
bpy.context.view_layer.objects.active = TIS
bpy.ops.export_scene.gltf(
    filepath=str(OUT / "neutral_base_head_v6.glb"),
    export_format="GLB",
    use_selection=True,
    export_yup=True,
)
bpy.ops.object.select_all(action="DESELECT")

LOG["objects_total_blend"] = len(bpy.data.objects)
LOG["objects_exported_glb"] = len(FINAL)
(WORK / "build_log_v6.json").write_text(json.dumps(LOG, indent=1))
print("BUILD_V6_DONE")
print(json.dumps(LOG, indent=1))
