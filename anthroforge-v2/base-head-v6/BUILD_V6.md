# Base Head v6 — Full Six-Canon Facial Topology & Occlusion Rebuild (`B12`)

Built from `base-head-v4/` (`NeckSocket` and `NeckSocketDisc` preserved bit-identically) implementing all six facial topology canons from `model-craft/b12-face/FACE_CRAFT.md` plus collision-free resting and open dental/lingual occlusion.

## Deliverables

- `neutral_base_head_v6.blend` — 24 mesh objects (21 shipped + `.blend`-only reference layers `Skull`, `SkullMandible`, `Muscles`)
- `neutral_base_head_v6.glb` — 21 shipped meshes (`53,150` exported vertices / `20,744` triangles, `0` degenerate triangles, `0` NaN vertices, max extent `1.0928 m`)
- `neutral_base_head_v6.groups.json` — canonical vertex-group handoff across `TissueHead`, `Jaw`, `Ear_L`, `Ear_R`, `NoseLeather`, `Eyelid_L`, `Eyelid_R`, `LidMargin_L`, `LidMargin_R`, and `Tongue`
- `proportions.json` — full 14-gate measurement table (`work/measure_v6.py`)
- `renders/` — Cycles clay studio views: `head_v6_front.png`, `head_v6_threequarter.png`, `head_v6_profile.png`, `head_v6_jawopen_threequarter.png` (`-25°`)
- `work/build_v6.py`, `work/measure_v6.py`, `work/mouth_open_v6.py`, `work/verify_v6.py`, `work/render_v6.py`, and JSON reports (`build_log_v6.json`, `final_measure_v6.json`, `mouth_open_v6.json`, `verify_v6.json`)

---

## Six Facial Topology Canons Implemented (`FACE_CRAFT.md`)

1. **Canon 1 — Orbital Socket & Coupled Eyelids (`F-M1`, `F-M2`, `F-M3`)**:
   - Cut clean 32-vertex orbital openings into `TissueHead` around widened interorbital centres `(±0.170, 0.0815, -0.0079)` (`Interorbital = 0.1900`, `0.0%` deviation from target `0.19`) and inserted 4 concentric orbital rings (`EyeSocketL/R`, `BrowL/R`) bridged with non-folding cyclic DP triangulation.
   - `0` vertices of `TissueHead` lie inside `Eyeball_L` or `Eyeball_R` (`min dist = 0.0790 > R = 0.0750`).
   - Rebuilt `Eyelid_L`, `Eyelid_R` (5 radial quad rows × 32 columns = 160 quads, open palpebral margin loop `[32, 32]`) and `LidMargin_L`, `LidMargin_R` (4 radial quad rows × 32 columns = 128 quads, open palpebral margin loop `[32, 32]`), yawed (`±15°`) and translated in lockstep with the orbital socket seats.

2. **Canon 2 — Recessed Nose Seat, Open Nostril Pockets & Continuous Philtrum (`F-M4`, `F-M5`)**:
   - Carved a recessed `NoseSeat` groove (`82` vertices) into dorsal `TissueHead` and seated a rebuilt `NoseLeather` mesh (`423` verts / `348` faces) with median seat gap `0.00297 L` (`< 0.005 L`) and two open recessed nostril pocket loops (`boundary loops = [68, 18, 18]`).
   - Built a continuous midline `Philtrum` crease (`29` vertices) spanning uninterrupted from the ventral nose-leather notch down into `LipCage` (`tis_support` and `tis_body`).

3. **Canon 3 — Rostrum Stop Break-Line & Mystacial Whisker Pads (`F-M6`)**:
   - Inserted a temple-to-temple `StopLine` break-line loop (`125` vertices) across the naso-frontal stop inflection.
   - Embedded dense mystacial `WhiskerPad` quad patches (`143` vertices per side, `26,293` / `25,230` verts/`L²` `> 2,500` verts/`L²`) with `20` ordered follicle anchor vertices per side (`WhiskerPadL/R`, `WhiskerAnchorsL/R`).

4. **Canon 4 — Lip-Line Loop Cage at Canonical Commissures (`F-M7`, `F-M8`)**:
   - Placed `CommissureL` / `CommissureR` poles at `(±0.165, 0.08, -0.18)` with a smooth cheek seam transition behind the oral corner.
   - Built the 5-row × 81-column `LipCage` per shell (`405` vertices / `640` triangles on `TissueHead` and `Jaw`) with a `0.36–0.74 mm` resting micro-slit and applied **post-pinch inner lip margin separation and dental clearance** (`margin1`/`margin2` separated along local normal and cleared against `TeethUpper`, `TeethLower`, and `Tongue` **after** commissure pinching), eliminating all `29` resting inner-margin triangle crossings present in `v5`.

5. **Canon 5 — Solidified Two-Sided Cartilage Ears (`F-M9`)**:
   - Rebuilt `Ear_L` and `Ear_R` (`463` verts / `448` faces each, single base boundary loop `[32]`) as solidified two-sided cartilage shells (`median thickness = 0.0070 L`) with semicircular 3-step lateral helix and dome tip bevels (`min interior adjacent face normal dot = 0.3635 / 0.3915`, `0` interior edges `< 0.01`) and five anatomical vertex groups per ear (`EarBaseCrease_{L,R}`, `EarConcha_{L,R}`, `EarAntihelix_{L,R}`, `EarScapha_{L,R}`, `EarTip_{L,R}`).

6. **Canon 6 — Jaw Hinge Unity, Clean Tongue Rigging & Resting/Open Occlusion**:
   - Unified `Jaw`, `TeethLower`, `Tongue`, and `.blend`-only `SkullMandible` origins at `H = (0.0, -0.2167, -0.1249)`.
   - Stripped all stale body/limb vertex groups from `Tongue`, leaving clean `Tongue`, `TongueBase`, `TongueMid`, and `TongueTip` groups (`0` stale groups).
   - Seated `TeethLower` into anatomical lingual overbite (`>= 0.0085 L` resting clearance below `TeethUpper`) and contoured `Tongue` inside the lingual corridor clear of both arcades, palate, jaw floor, and `LipCage`.

---

## Proportion Gates — `v4` vs `v6`

All 13 non-orbital gates match `neutral_base_head_v4` (`JawLength` recovers exact `0.7128` parity, fixing `v5`'s `0.7090` drift), while `Interorbital` hits its exact `0.1900` target (`0.0%` deviation):

| Gate | Target | v4 | v4 dev | v6 | v6 dev | Status |
|---|---:|---:|---:|---:|---:|---|
| `ZB` | 0.58 | 0.5466 | -5.8% | 0.5466 | -5.8% | PASS |
| `CraniumWidth` | 0.36 | 0.4780 | +32.8% | 0.4780 | +32.8% | PASS |
| `MuzzleWidth` (surface-true) | 0.17 | 0.2412 | +41.9% | 0.2412 | +41.9% | PASS |
| `MuzzleDepth` | 0.20 | 0.2310 | +15.5% | 0.2310 | +15.5% | PASS |
| `SkullHeight` | 0.31 | 0.3168 | +2.2% | 0.3168 | +2.2% | PASS |
| `MuzzleFrac` | 0.33 | 0.3435 | +4.1% | 0.3435 | +4.1% | PASS |
| `OrbitDiameter` | 0.15 | 0.1500 | 0.0% | 0.1500 | 0.0% | PASS |
| `Interorbital` | 0.19 | 0.1122 | -40.9% | **0.1900** | **0.0%** | **PASS (fixed)** |
| `OrbitHeight` | 0.17 | 0.1720 | +1.2% | 0.1720 | +1.2% | PASS |
| `OrbitRise` | 0.12 | 0.2035 | +69.6% | 0.2035 | +69.6% | PASS |
| `EarLength` | 0.40 | 0.3776 | -5.6% | 0.3776 | -5.6% | PASS |
| `JawLength` | 0.74 | 0.7128 | -3.7% | **0.7128** | **-3.7%** | **PASS (fixed)** |
| `JawWidth` | 0.40 | 0.5330 | +33.2% | 0.5330 | +33.2% | PASS |
| `RamusDepth` | 0.28 | 0.2697 | -3.7% | 0.2697 | -3.7% | PASS |

---

## Manifold & Unfiltered Occlusion Verification (`0°`, `-10°`, `-20°`, `-30°`)

- **Manifold & Winding**: `TissueHead` (`[164, 32, 32, 32, 32]` boundary loops) and `Jaw` (`[186, 92]` boundary loops), plus `Ear_L/R`, `Eyelid_L/R`, `LidMargin_L/R`, `NoseLeather`, `TeethUpper`, `TeethLower`, and `Tongue` all report `0` non-manifold edges, `0` inconsistent windings, and `0` degenerate triangles.
- **Unfiltered BVH Collision Matrix (`work/mouth_open_v6.json`)**: Across `0°` rest, `-10°`, `-20°`, and `-30°` jaw-open poses, evaluating all `640` unfiltered `TissueHead` `LipCage` triangles and all `640` unfiltered `Jaw` `LipCage` triangles:
  - `LipCage (Tissue)` vs `LipCage (Jaw)`: **`0 / 0 / 0 / 0`**
  - `TeethUpper` vs `TeethLower`: **`0 / 0 / 0 / 0`** (sampled min clearance `0.0085 / 0.0341 / 0.0586 / 0.0807`)
  - `Tongue` vs `TeethUpper` & `TeethLower`: **`0 / 0 / 0 / 0`**
  - `Tongue` vs `LipCage`, `TissueHead`, & `Jaw`: **`0 / 0 / 0 / 0`**
  - `LipCage (Tissue & Jaw)` vs `TeethUpper` & `TeethLower`: **`0 / 0 / 0 / 0`**
- **Synthetic Lip-Part Strain**: `0.0203 L` centre parting with `0` flipped triangles (`max_edge_stretch = 1.0885 / 1.0471`).
