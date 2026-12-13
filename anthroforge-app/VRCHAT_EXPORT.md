# Unity / VRChat avatar export

AnthroForge's web studio GLB exporters (`anthroforge-v2/anthroforge_3d_pro_v2.html` and `anthroforge-app/telegram-miniapp/index.html`) write a skinned 36-bone glTF 2.0 avatar using canonical joint names (`Root`, `Pelvis`, `Spine1`, ..., `Gen04`). The Blender sidecar converts that GLB into an FBX with Unity Humanoid bone names and preserves the armature and mesh weights.

> **Core GLB limitation:** AnthroForge Core exports (`core.geometry.write_glb` and MCP `export_run`) currently write **unskinned static meshes** (`asset.extras.rigged: false`, 0 skins/joints). `tools/blender/export_unity_fbx.py` rejects unskinned Core GLBs with an actionable error. To convert to Unity/VRChat FBX, export a rigged 36-bone GLB from the web studio or rig the mesh with an armature in Blender first.

## Requirements

- Blender 3.6 LTS or newer with built-in glTF and FBX support.
- A skinned AnthroForge GLB with the expected 36-bone source rig (canonical unprefixed joint names; legacy `bone_`-prefixed web GLBs are also normalized automatically by the sidecar).
- Unity with the VRChat Creator Companion / VRChat SDK for final upload.

## Convert

    blender --background --python tools/blender/export_unity_fbx.py -- --input avatar.glb --output avatar_vrchat.fbx --profile vrchat

The script refuses export if the GLB is an unskinned Core mesh (`asset.extras.rigged=false`) or if the source armature or required humanoid bones are missing. It automatically strips optional legacy `bone_` prefixes, then renames standard body bones and matching vertex groups so skin weights remain bound to the correct joints. Tail, wing, ear and other extension bones remain as extras. A companion `.avatar-report.json` records the mapping and remaining work.

## Unity / VRChat finalization

1. Import the FBX into Unity and set Rig > Animation Type to **Humanoid**.
2. Configure the Avatar mapping and resolve invalid bone or pose warnings.
3. Add eye-look transforms/constraints if eye tracking is desired.
4. Add viseme blendshapes (or a jaw-based fallback), blink shapes, and expression blendshapes; configure the VRChat expression parameters/menu.
5. Add PhysBones and colliders for ears, tail, wings, hair and other secondary motion.
6. Add the VRChat Avatar Descriptor, configure view position and lip-sync, then run the SDK's Build & Test validation.

**Honest status:** FBX conversion is automated; Unity Humanoid validation, facial expression authoring, PhysBones, and VRChat SDK upload are not yet automated. The exporter never labels the result upload-ready merely because an FBX file was written.

## Other targets

The FBX can be imported into Unity or Unreal as a rigged interchange asset. Unreal may need target-skeleton retarget/IK setup. Blender `.blend` remains the editable source route; GLB remains the portable preview/share route. DAE and platform-specific optimization profiles remain future work.
