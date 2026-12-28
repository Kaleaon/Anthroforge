# Unified Social-VR (VRChat PC / Mobile) & VRM Avatar Export

AnthroForge's unified avatar pipeline exports consolidated, ranked avatars directly from **Python Core** (`core.avatar_pipeline` / `core.build.build_character`), **MCP** (`export_run`), **Web Studios** (`anthroforge_3d_pro_v2.html` and `telegram-miniapp/index.html`), and the **Blender FBX sidecar** (`tools/blender/export_unity_fbx.py`).

> **Unskinned static GLBs:** Static geometry written without a skin (`asset.extras.rigged: false`, 0 armatures/skins) is rejected by `tools/blender/export_unity_fbx.py` with actionable recovery guidance. Export a skinned avatar GLB from Python Core / Web Studios or rig the mesh with an armature in Blender first.

## Shared Canonical Rig & Morph Contract

- **54 Unity/VRM Humanoid Bones** (canonical names with zero `bone_` prefixes; legacy `bone_`-prefixed GLBs are also normalized automatically by the Blender FBX sidecar): `Hips`, `Spine`, `Chest`, `Neck`, `Head`, `Jaw`, `LeftEye`, `RightEye`, `LeftShoulder`/`RightShoulder` (clavicles), arms, legs, toes, and all 30 articulated finger joints (`{Left,Right}{Thumb,Index,Middle,Ring,Little}{Proximal,Intermediate,Distal}`).
- **Furry Secondary Motion Bones**: `Ear_L`, `Ear_R`, `Tail_1`, `Tail_2`, `Tail_3` (plus wings in Web Studios). Total bone count stays under 75 (**Excellent** on VRChat PC & Mobile).
- **4-Bone Normalized LBS Skinning**: Every vertex is limited to at most 4 normalized bone influences summing to `1.0`.
- **Facial Expressions & Speech**: 24 FACS fine blendshapes + 12 spoken visemes + unilateral blinks (`Blink_L`, `Blink_R`) generated on the `Head` mesh (0 morphs on `Body` for PC & VRM).

## Export Profiles

| Profile | Format | Meshes | Materials | Triangles | Morphs | Target Rank |
|---|---|---:|---:|---:|---:|---|
| `vrchat-pc` | `.glb` / `.fbx` | ≤ 2 (`Body` + `Head`) | ≤ 8 | ≤ 70,000 | ≤ 64 head-only (38 shipped) | Good / Excellent |
| `vrchat-mobile` | `.glb` / `.fbx` | 1 (`Avatar_Mobile`) | 1 (≤1024px atlas) | ≤ 15,000 | ≤ 16 core | Medium / Good (visible on Quest) |
| `vrm` | `.vrm` (VRM 0.x) | ≤ 2 (`Body` + `Head`) | ≤ 8 | ≤ 70,000 | 38 head morphs + VRM groups | VTuber-ready (54 Humanoid, gaze bounds, SpringBones) |

## Automated Export Gate

Every export is checked before download/write and **blocked** if it:
- exceeds target mesh, material, triangle, morph, or file-size caps (≤ 10 MB on Mobile),
- contains non-finite (`NaN`/`Inf`) vertex positions,
- drops or unnormalizes skin weights,
- carries legacy `bone_` node prefixes, or
- misses any of the 54 Humanoid bone slots (or VRM 0.x metadata/gaze/SpringBone requirements for `.vrm`).

## Convert to Unity / VRChat FBX (Blender 5.2+)

    blender --background --python tools/blender/export_unity_fbx.py -- \
        --input avatar_vrchat_pc.glb --output avatar_vrchat.fbx --profile vrchat-pc

For Quest / Android builds, pass `--profile vrchat-mobile`. A companion `.avatar-report.json` records the 54-bone verification, mesh/triangle/blendshape counts, and remaining Unity SDK steps. Direct upload to VRChat servers via user credentials remains out of scope and is performed via the VRChat SDK in Unity.
