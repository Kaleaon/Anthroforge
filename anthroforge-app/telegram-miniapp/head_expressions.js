"use strict";
/**
 * head_expressions.js — Shared Babylon.js v5 Head Morph & FACS Expression Runtime
 *
 * Consumed by BOTH:
 *   - anthroforge-v2/anthroforge_3d_pro_v2.html
 *   - anthroforge-app/telegram-miniapp/index.html
 *
 * Reuses `applySliderVector` from `slider-lab/apply_sliders.js` for bind-pose
 * delta evaluation and mirrors `core/expressions.py` normative composition order:
 *   1. Resting cranial shape sliders (37 head.*)
 *   2. 7 emotion masters (+ Threat defensive variant) x species expression_gains
 *   3. 24 FACS fine-slider user offsets
 *   4. Soft couplings (jaw-open lip-tighten fade, felid flehmen remap)
 *   5. Baseline clamps (head.brow.scowl + expr.brow.lower <= 100, fennec ear cap)
 *   6. Animation-tier blink (expr.lid.blink)
 */
(function (root, factory) {
  if (typeof module !== "undefined" && module.exports) {
    module.exports = factory(require("../../anthroforge-v2/slider-lab/apply_sliders.js"));
  } else {
    root.AFHeadExpressions = factory(root);
  }
})(typeof globalThis !== "undefined" ? globalThis : window, function (sliderLib) {
  const applySliderVector = sliderLib.applySliderVector;

  const MASTER_LIST = [
    { id: "expr.master.happy", label: "Happy" },
    { id: "expr.master.angry", label: "Angry" },
    { id: "expr.master.threat", label: "Threat" },
    { id: "expr.master.fearful", label: "Fearful" },
    { id: "expr.master.surprised", label: "Surprised" },
    { id: "expr.master.sad", label: "Sad" },
    { id: "expr.master.disgusted", label: "Disgusted" },
  ];

  const FACS_GROUPS = [
    { id: "expr/brow", label: "Brow (AU1 / AU2 / AU4)" },
    { id: "expr/lids-cheeks", label: "Lids & Cheeks (AU5–AU7 / Blink)" },
    { id: "expr/nose-muzzle", label: "Nose & Muzzle (AU9 / AU10 / Whisker)" },
    { id: "expr/lips-mouth", label: "Lips & Mouth (AU12–AU24)" },
    { id: "expr/jaw", label: "Jaw Pose (AU26 / Shift / Protrude)" },
    { id: "expr/ears", label: "Ear Pose (EAD Forward / Back / Flatten / Swivel)" },
  ];

  function resolveSpeciesProfile(speciesId, pack) {
    const profiles = (pack && pack.species_profiles) || {};
    const key = String(speciesId || "neutral").trim().toLowerCase();
    if (profiles[key]) return { name: key, profile: profiles[key] };
    for (const cand of ["wolf", "fennec", "red_fox", "lion", "panther", "cat", "dog", "orc", "bear", "badger", "serval", "clydesdale", "owl"]) {
      if (key.includes(cand)) return { name: cand, profile: profiles[cand] };
    }
    return { name: "neutral", profile: profiles.neutral || { channels: {}, exceptions: {}, ceilings: {}, flehmen: false, slow_blink_tempo: 1.0 } };
  }

  /**
   * Normative expression evaluation matching core/expressions.py verbatim.
   */
  function evaluateExpressions(masters, fineOffsets, headSliders, speciesId, pack) {
    const { name: speciesProfile, profile } = resolveSpeciesProfile(speciesId, pack);
    const channels = profile.channels || {};
    const exceptions = profile.exceptions || {};
    const ceilings = profile.ceilings || {};
    const flehmenEnabled = Boolean(profile.flehmen);
    const masterDefs = (pack && pack.masters) || {};
    const channelMap = (pack && pack.channels) || {};
    const sliderDefs = (pack && pack.sliders) || {};

    const accum = {};
    for (const fid of Object.keys(channelMap)) accum[fid] = 0;

    const activeMasters = {};
    const warnings = [];

    // 1. Master vectors x species channel gains & exceptions
    for (const [mid, rawVal] of Object.entries(masters || {})) {
      const intensity = Math.max(0, Math.min(100, Number(rawVal) || 0));
      if (intensity < 1e-12) continue;
      const weights = masterDefs[mid];
      if (!weights) continue;
      activeMasters[mid] = intensity;
      for (const [fid, w] of Object.entries(weights)) {
        if (!(fid in accum)) continue;
        const ch = channelMap[fid];
        const gain = fid in exceptions ? exceptions[fid] : (ch in channels ? channels[ch] : 1.0);
        accum[fid] += intensity * w * gain;
      }
    }

    // 2. User fine-slider offsets (blink handled in animation tier)
    let blinkVal = 0;
    for (const [fid, rawVal] of Object.entries(fineOffsets || {})) {
      const v = Number(rawVal) || 0;
      if (fid === "expr.lid.blink") {
        blinkVal = v;
        continue;
      }
      if (fid in accum) accum[fid] += v;
    }

    // 3a. Felid flehmen remap when expr.lip.lift > 60
    let flehmenBlend = 0;
    if (flehmenEnabled && accum["expr.lip.lift"] > 60) {
      flehmenBlend = Math.min(1, (accum["expr.lip.lift"] - 60) / 40);
      accum["expr.jaw.open"] += 15 * flehmenBlend;
      accum["expr.lid.tighten"] += 10 * flehmenBlend;
    }

    // 3b. Lip press fades with jaw opening
    const jawOpenPre = Math.max(0, Math.min(100, accum["expr.jaw.open"] || 0));
    if (jawOpenPre > 40 && accum["expr.lip.tighten"] > 0) {
      const fade = Math.max(0, 1 - (jawOpenPre - 40) / 60);
      accum["expr.lip.tighten"] *= fade;
    }

    // 4. Baseline clamp: expr.brow.lower shares ceiling 100 with head.brow.scowl
    const restingScowl = Math.max(0, Number((headSliders || {})["head.brow.scowl"]) || 0);
    const browCeil = Math.max(0, 100 - restingScowl);
    if (accum["expr.brow.lower"] > browCeil) {
      warnings.push(
        `expr.brow.lower clamped ${accum["expr.brow.lower"].toFixed(1)} -> ${browCeil.toFixed(1)} (head.brow.scowl=${restingScowl.toFixed(1)})`
      );
      accum["expr.brow.lower"] = browCeil;
    }

    // 5. Range & species ceiling clamps
    const fineSliders = {};
    for (const [fid, val] of Object.entries(accum)) {
      const sdef = sliderDefs[fid];
      let lo = fid === "expr.jaw.shift" ? -100 : 0;
      let hi = 100;
      if (sdef && sdef.range) {
        lo = sdef.range.min;
        hi = Math.min(sdef.range.max, sdef.range.safe_max != null ? sdef.range.safe_max : sdef.range.max);
      }
      if (fid in ceilings) hi = Math.min(hi, ceilings[fid]);
      const clamped = Math.max(lo, Math.min(hi, val));
      if (Math.abs(clamped) >= 1e-12) fineSliders[fid] = clamped;
    }

    // 6. Blink animation tier
    if (Math.abs(blinkVal) >= 1e-12) {
      fineSliders["expr.lid.blink"] = Math.max(0, Math.min(100, blinkVal));
    }

    return { fineSliders, activeMasters, speciesProfile, flehmenBlend, warnings };
  }

  /** Build intrinsic XYZ rotation matrix in glTF coordinates matching Blender Z-up pose. */
  function rotMatrixFromBlenderDeg(rxDeg, ryDeg, rzDeg) {
    // Blender (x, y, z) -> glTF (-x, z, y)
    const rx = (rxDeg * Math.PI) / 180;
    const ry = (ryDeg * Math.PI) / 180;
    const rz = (rzDeg * Math.PI) / 180;
    const cx = Math.cos(rx), sx = Math.sin(rx);
    const cy = Math.cos(ry), sy = Math.sin(ry);
    const cz = Math.cos(rz), sz = Math.sin(rz);
    // R_b = Rz * Ry * Rx
    const rb = [
      cz * cy, cz * sy * sx - sz * cx, cz * sy * cx + sz * sx,
      sz * cy, sz * sy * sx + cz * cx, sz * sy * cx - cz * sx,
      -sy,     cy * sx,                cy * cx,
    ];
    // Convert R_b to glTF: M * R_b * M^T where M = [[-1,0,0],[0,0,1],[0,1,0]]
    // M * v = (-vx, vz, vy); M^T * g = (-gx, gz, gy)
    const applyM = (vx, vy, vz) => [-vx, vz, vy];
    const basis = [
      applyM(-rb[0], -rb[3], -rb[6]), // col 0: M * R_b * (-1,0,0)
      applyM(rb[2], rb[5], rb[8]),    // col 1: M * R_b * (0,0,1)
      applyM(rb[1], rb[4], rb[7]),    // col 2: M * R_b * (0,1,0)
    ];
    return [
      basis[0][0], basis[1][0], basis[2][0],
      basis[0][1], basis[1][1], basis[2][1],
      basis[0][2], basis[1][2], basis[2][2],
    ];
  }

  function applyRigidPoseInPlace(positions, pivot, mat9, translate) {
    const px = pivot[0], py = pivot[1], pz = pivot[2];
    const tx = translate ? translate[0] : 0;
    const ty = translate ? translate[1] : 0;
    const tz = translate ? translate[2] : 0;
    const m0 = mat9[0], m1 = mat9[1], m2 = mat9[2];
    const m3 = mat9[3], m4 = mat9[4], m5 = mat9[5];
    const m6 = mat9[6], m7 = mat9[7], m8 = mat9[8];
    for (let i = 0; i < positions.length; i += 3) {
      const dx = positions[i] - px;
      const dy = positions[i + 1] - py;
      const dz = positions[i + 2] - pz;
      positions[i]     = m0 * dx + m1 * dy + m2 * dz + px + tx;
      positions[i + 1] = m3 * dx + m4 * dy + m5 * dz + py + ty;
      positions[i + 2] = m6 * dx + m7 * dy + m8 * dz + pz + tz;
    }
  }

  /**
   * Pure-JS bind-pose evaluator using apply_sliders.js (`applySliderVector`)
   * plus rigid jaw & ear poses. Works in both Node.js and browsers!
   */
  function evaluateHeadPack(pack, headSliders, exprFine) {
    const combined = Object.assign({}, headSliders || {}, exprFine || {});
    const surfaceNames = ["TissueHead", "Jaw", "Ear_L", "Ear_R"];
    const outMeshes = {};
    const allWarnings = [];

    // Build per-mesh normalised vectors & instances for applySliderVector
    for (const mname of surfaceNames) {
      const mdata = pack.meshes[mname];
      if (!mdata) continue;
      const bindPos = Float32Array.from(mdata.positions);
      const indices = mdata.indices;
      const meshInstances = {};
      const meshRecords = {};
      const normVector = {};

      for (const [sid, rawVal] of Object.entries(combined)) {
        const v = Number(rawVal) || 0;
        if (Math.abs(v) < 1e-12) continue;
        const inst = pack.instances[sid];
        if (!inst || !inst.meshes || !inst.meshes[mname]) continue;
        const us = inst.unit_scale || 100;
        meshInstances[sid] = inst.meshes[mname];
        const sdef = pack.sliders[sid];
        if (sdef && sdef.range) {
          meshRecords[sid] = {
            range: {
              min: sdef.range.min / us,
              max: sdef.range.max / us,
              safe_max: (sdef.range.safe_max != null ? sdef.range.safe_max : sdef.range.max) / us,
            },
          };
        }
        normVector[sid] = v / us;
      }

      const res = applySliderVector(bindPos, indices, meshInstances, normVector, meshRecords);
      outMeshes[mname] = { positions: res.positions, normals: res.normals, indices };
      if (res.warnings.length) allWarnings.push(...res.warnings);
    }

    // Apply rigid poses for Jaw and Ears
    let jawRx = 0, jawTx = 0, jawTy = 0, jawTz = 0, jawPivot = null;
    let earRx = 0, earRy = 0, earRz = 0, earPivotL = null, earPivotR = null;

    for (const [sid, rawVal] of Object.entries(combined)) {
      const v = Number(rawVal) || 0;
      if (Math.abs(v) < 1e-12) continue;
      const inst = pack.instances[sid];
      if (!inst || !inst.pose) continue;
      const w = v / (inst.unit_scale || 100);
      const p = inst.pose;
      if (p.target === "jaw") {
        if (p.pivot_gltf) jawPivot = p.pivot_gltf;
        if (p.rot_x_deg) jawRx += w * p.rot_x_deg;
        if (p.translate_gltf) {
          jawTx += w * p.translate_gltf[0];
          jawTy += w * p.translate_gltf[1];
          jawTz += w * p.translate_gltf[2];
        }
      } else if (p.target === "ears") {
        if (p.pivot_l_gltf) earPivotL = p.pivot_l_gltf;
        if (p.pivot_r_gltf) earPivotR = p.pivot_r_gltf;
        if (p.rot_x_deg) earRx += w * p.rot_x_deg;
        if (p.rot_y_deg) earRy += w * p.rot_y_deg;
        if (p.rot_z_deg) earRz += w * p.rot_z_deg;
      }
    }

    if (outMeshes.Jaw && jawPivot && (Math.abs(jawRx) > 1e-6 || Math.hypot(jawTx, jawTy, jawTz) > 1e-7)) {
      const Rj = rotMatrixFromBlenderDeg(jawRx, 0, 0);
      applyRigidPoseInPlace(outMeshes.Jaw.positions, jawPivot, Rj, [jawTx, jawTy, jawTz]);
      outMeshes.Jaw.normals = sliderLib.computeVertexNormals(outMeshes.Jaw.positions, outMeshes.Jaw.indices);
    }
    if (outMeshes.Ear_L && outMeshes.Ear_R && earPivotL && earPivotR &&
        (Math.abs(earRx) > 1e-6 || Math.abs(earRy) > 1e-6 || Math.abs(earRz) > 1e-6)) {
      const Rel = rotMatrixFromBlenderDeg(earRx, earRy, earRz);
      const Rer = rotMatrixFromBlenderDeg(earRx, -earRy, -earRz);
      applyRigidPoseInPlace(outMeshes.Ear_L.positions, earPivotL, Rel, null);
      applyRigidPoseInPlace(outMeshes.Ear_R.positions, earPivotR, Rer, null);
      outMeshes.Ear_L.normals = sliderLib.computeVertexNormals(outMeshes.Ear_L.positions, outMeshes.Ear_L.indices);
      outMeshes.Ear_R.normals = sliderLib.computeVertexNormals(outMeshes.Ear_R.positions, outMeshes.Ear_R.indices);
    }

    return { meshes: outMeshes, warnings: allWarnings };
  }

  /**
   * Studio controller for Babylon.js web studios (Pro Studio & Telegram Mini App).
   */
  function createStudioHeadController(opts) {
    const BABYLON = opts.BABYLON;
    const getScene = opts.getScene;
    const getHeadNode = opts.getHeadNode;
    const packUrl = opts.packUrl;
    const onUpdate = opts.onUpdate || function () {};

    const exprState = {
      species: "wolf",
      threatDefensive: false,
      masters: {},
      fine: {},
      head: {},
      v5Visible: true,
      autoBlink: false,
      loaded: false,
      lastEval: null,
      lastWarnings: [],
    };
    for (const m of MASTER_LIST) exprState.masters[m.id] = 0;

    let pack = null;
    let v5Root = null;
    const babylonMeshes = {};
    let uiRootExpr = null;
    let uiRootCranial = null;

    function buildBabylonMeshes() {
      const scene = getScene();
      if (!scene || !pack) return;
      if (v5Root) v5Root.dispose();
      v5Root = new BABYLON.TransformNode("v5_head_root", scene);
      const headNode = getHeadNode ? getHeadNode() : null;
      if (headNode) v5Root.parent = headNode;
      // Scale & seat base-head-v5 cleanly onto the studio avatar head socket
      v5Root.scaling = new BABYLON.Vector3(0.32, 0.32, 0.32);
      v5Root.position = new BABYLON.Vector3(0, 0.14, 0.04);

      const mat = new BABYLON.PBRMaterial("v5HeadMat", scene);
      mat.albedoColor = new BABYLON.Color3(0.56, 0.50, 0.46);
      mat.metallic = 0.05;
      mat.roughness = 0.72;
      mat.backFaceCulling = false;

      for (const mname of ["TissueHead", "Jaw", "Ear_L", "Ear_R"]) {
        const mdata = pack.meshes[mname];
        if (!mdata) continue;
        const mesh = new BABYLON.Mesh("v5_" + mname, scene);
        const vd = new BABYLON.VertexData();
        vd.positions = Float32Array.from(mdata.positions);
        vd.indices = mdata.indices.slice();
        vd.normals = sliderLib.computeVertexNormals(vd.positions, vd.indices);
        vd.applyToMesh(mesh, true); // updatable = true for bind-pose deformation
        mesh.material = mat;
        mesh.parent = v5Root;
        mesh.setEnabled(exprState.v5Visible);
        babylonMeshes[mname] = mesh;
      }
    }

    function applyNow() {
      if (!pack) return null;
      // Map threat master to threat_defensive when toggle is active
      const effMasters = Object.assign({}, exprState.masters);
      if (exprState.threatDefensive && effMasters["expr.master.threat"] > 0) {
        effMasters["expr.master.threat_defensive"] = effMasters["expr.master.threat"];
        effMasters["expr.master.threat"] = 0;
      }
      const ev = evaluateExpressions(effMasters, exprState.fine, exprState.head, exprState.species, pack);
      const res = evaluateHeadPack(pack, exprState.head, ev.fineSliders);

      for (const [mname, mres] of Object.entries(res.meshes)) {
        const bmesh = babylonMeshes[mname];
        if (!bmesh) continue;
        bmesh.updateVerticesData(BABYLON.VertexBuffer.PositionKind, mres.positions, false, false);
        bmesh.updateVerticesData(BABYLON.VertexBuffer.NormalKind, mres.normals, false, false);
        if (bmesh.refreshBoundingInfo) bmesh.refreshBoundingInfo(true);
      }
      exprState.lastEval = ev;
      exprState.lastWarnings = ev.warnings.concat(res.warnings.map((w) => w.note || String(w)));
      updateReadout();
      onUpdate(ev, res);
      return { ev, res };
    }

    function updateReadout() {
      if (!uiRootExpr || !exprState.lastEval) return;
      const readout = uiRootExpr.querySelector("[data-facs-readout]");
      if (readout) {
        const active = Object.entries(exprState.lastEval.fineSliders)
          .filter(([, v]) => Math.abs(v) >= 0.5)
          .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))
          .slice(0, 6)
          .map(([k, v]) => `${k.replace("expr.", "")}:${v.toFixed(0)}`)
          .join(" · ");
        readout.textContent = active || "Neutral resting pose";
      }
      const warnEl = uiRootExpr.querySelector("[data-facs-warnings]");
      if (warnEl) {
        if (exprState.lastWarnings.length) {
          warnEl.textContent = exprState.lastWarnings.join(" | ");
          warnEl.classList.remove("hidden");
        } else {
          warnEl.textContent = "";
          warnEl.classList.add("hidden");
        }
      }
    }

    function renderPanels() {
      if (!pack) return;
      if (uiRootExpr) {
        const speciesOpts = Object.keys(pack.species_profiles || {})
          .map((s) => `<option value="${s}" ${s === exprState.species ? "selected" : ""}>${s.replace("_", " ").toUpperCase()}</option>`)
          .join("");

        const masterHtml = MASTER_LIST.map((m) => `
          <div>
            <div class="flex justify-between text-[11px] mb-0.5">
              <span class="text-slate-200 font-medium">${m.label}</span>
              <span data-mval="${m.id}" class="font-mono-code text-amber-300">0%</span>
            </div>
            <input type="range" min="0" max="100" step="1" value="0" data-master="${m.id}" class="w-full" />
          </div>
        `).join("");

        const fineByGroup = {};
        for (const sdef of Object.values(pack.sliders || {})) {
          if (!sdef.id.startsWith("expr.")) continue;
          (fineByGroup[sdef.group] = fineByGroup[sdef.group] || []).push(sdef);
        }
        const fineHtml = FACS_GROUPS.map((g) => {
          const items = (fineByGroup[g.id] || []).sort((a, b) => a.id.localeCompare(b.id));
          const rows = items.map((s) => `
            <div>
              <div class="flex justify-between text-[10px] mb-0.5">
                <span class="text-slate-300">${s.label}</span>
                <span data-fval="${s.id}" class="font-mono-code text-cyan-300">0</span>
              </div>
              <input type="range" min="${s.range.min}" max="${s.range.max}" step="1" value="0" data-fine="${s.id}" class="w-full" />
            </div>
          `).join("");
          return `
            <details class="bg-slate-950/70 border border-slate-800 rounded p-2">
              <summary class="text-[11px] font-semibold text-cyan-300 cursor-pointer select-none">${g.label} (${items.length})</summary>
              <div class="mt-2 space-y-1.5">${rows}</div>
            </details>
          `;
        }).join("");

        uiRootExpr.innerHTML = `
          <div class="flex items-center justify-between">
            <h3 class="text-xs font-bold uppercase tracking-wider text-amber-400">FACS Emotion Masters &amp; v5 Head</h3>
            <button type="button" data-btn-reset-expr class="text-[10px] px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-amber-300 border border-amber-500/30">Reset Expr</button>
          </div>
          <div class="flex items-center gap-2 text-[11px]">
            <label class="text-slate-400 shrink-0">Species Gains:</label>
            <select data-sel-species class="flex-1 bg-slate-950 border border-slate-700 rounded px-2 py-1 text-[11px] text-slate-100">${speciesOpts}</select>
            <label class="flex items-center gap-1 text-[10px] text-slate-300 cursor-pointer">
              <input type="checkbox" data-chk-v5 ${exprState.v5Visible ? "checked" : ""} /> v5 Head
            </label>
          </div>
          <div class="flex items-center justify-between text-[10px] text-slate-400">
            <label class="flex items-center gap-1 cursor-pointer">
              <input type="checkbox" data-chk-threat-def /> Defensive Threat (ears flat)
            </label>
            <span class="font-mono-code text-emerald-400">af_head_neutral_v2</span>
          </div>
          <div class="space-y-1.5 pt-1">${masterHtml}</div>
          <div data-facs-readout class="text-[10px] font-mono-code text-slate-400 bg-slate-950/80 border border-slate-800 rounded px-2 py-1 truncate">Neutral resting pose</div>
          <div data-facs-warnings class="hidden text-[10px] font-mono-code text-amber-300 bg-amber-950/50 border border-amber-500/40 rounded px-2 py-1"></div>
          <div class="space-y-1.5 pt-1">
            <div class="text-[10px] uppercase tracking-wider text-slate-400 font-semibold">24 FACS Fine Controls</div>
            ${fineHtml}
          </div>
        `;

        uiRootExpr.querySelector("[data-sel-species]").addEventListener("change", (e) => {
          exprState.species = e.target.value;
          applyNow();
        });
        uiRootExpr.querySelector("[data-chk-v5]").addEventListener("change", (e) => {
          exprState.v5Visible = e.target.checked;
          for (const bm of Object.values(babylonMeshes)) bm.setEnabled(exprState.v5Visible);
        });
        uiRootExpr.querySelector("[data-chk-threat-def]").addEventListener("change", (e) => {
          exprState.threatDefensive = e.target.checked;
          applyNow();
        });
        uiRootExpr.querySelector("[data-btn-reset-expr]").addEventListener("click", () => {
          for (const m of MASTER_LIST) exprState.masters[m.id] = 0;
          exprState.fine = {};
          uiRootExpr.querySelectorAll("input[data-master]").forEach((el) => { el.value = "0"; });
          uiRootExpr.querySelectorAll("[data-mval]").forEach((el) => { el.textContent = "0%"; });
          uiRootExpr.querySelectorAll("input[data-fine]").forEach((el) => { el.value = "0"; });
          uiRootExpr.querySelectorAll("[data-fval]").forEach((el) => { el.textContent = "0"; });
          applyNow();
        });
        uiRootExpr.querySelectorAll("input[data-master]").forEach((el) => {
          el.addEventListener("input", () => {
            const id = el.getAttribute("data-master");
            const v = Number(el.value) || 0;
            exprState.masters[id] = v;
            const lbl = uiRootExpr.querySelector(`[data-mval="${id}"]`);
            if (lbl) lbl.textContent = `${v}%`;
            applyNow();
          });
        });
        uiRootExpr.querySelectorAll("input[data-fine]").forEach((el) => {
          el.addEventListener("input", () => {
            const id = el.getAttribute("data-fine");
            const v = Number(el.value) || 0;
            exprState.fine[id] = v;
            const lbl = uiRootExpr.querySelector(`[data-fval="${id}"]`);
            if (lbl) lbl.textContent = `${v}`;
            applyNow();
          });
        });
      }

      if (uiRootCranial) {
        const headByGroup = {};
        for (const sdef of Object.values(pack.sliders || {})) {
          if (!sdef.id.startsWith("head.")) continue;
          (headByGroup[sdef.group] = headByGroup[sdef.group] || []).push(sdef);
        }
        const groupsHtml = Object.keys(headByGroup).sort().map((g) => {
          const items = headByGroup[g].sort((a, b) => a.id.localeCompare(b.id));
          const rows = items.map((s) => `
            <div>
              <div class="flex justify-between text-[10px] mb-0.5">
                <span class="text-slate-300">${s.label}</span>
                <span data-hval="${s.id}" class="font-mono-code text-amber-300">0</span>
              </div>
              <input type="range" min="${s.range.min}" max="${s.range.max}" step="1" value="0" data-head="${s.id}" class="w-full" />
            </div>
          `).join("");
          return `
            <details class="bg-slate-950/70 border border-slate-800 rounded p-2">
              <summary class="text-[11px] font-semibold text-amber-300 cursor-pointer select-none">${g.replace("head/", "")} (${items.length})</summary>
              <div class="mt-2 space-y-1.5">${rows}</div>
            </details>
          `;
        }).join("");

        uiRootCranial.innerHTML = `
          <div class="flex items-center justify-between">
            <h3 class="text-xs font-bold uppercase tracking-wider text-amber-300">Canonical Cranial Morphs (37 head.*)</h3>
            <button type="button" data-btn-reset-head class="text-[10px] px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-amber-300 border border-amber-500/30">Reset</button>
          </div>
          <div class="space-y-1.5">${groupsHtml}</div>
        `;
        uiRootCranial.querySelector("[data-btn-reset-head]").addEventListener("click", () => {
          exprState.head = {};
          uiRootCranial.querySelectorAll("input[data-head]").forEach((el) => { el.value = "0"; });
          uiRootCranial.querySelectorAll("[data-hval]").forEach((el) => { el.textContent = "0"; });
          applyNow();
        });
        uiRootCranial.querySelectorAll("input[data-head]").forEach((el) => {
          el.addEventListener("input", () => {
            const id = el.getAttribute("data-head");
            const v = Number(el.value) || 0;
            exprState.head[id] = v;
            const lbl = uiRootCranial.querySelector(`[data-hval="${id}"]`);
            if (lbl) lbl.textContent = `${v}`;
            applyNow();
          });
        });
      }
    }

    async function init(exprContainer, cranialContainer) {
      uiRootExpr = exprContainer;
      uiRootCranial = cranialContainer;
      const resp = await fetch(packUrl);
      if (!resp.ok) throw new Error(`Failed to load head instance pack: ${packUrl} (${resp.status})`);
      pack = await resp.json();
      exprState.loaded = true;
      buildBabylonMeshes();
      renderPanels();
      applyNow();
      return pack;
    }

    return {
      state: exprState,
      init,
      applyNow,
      setSpecies(sp) {
        exprState.species = sp;
        if (uiRootExpr) {
          const sel = uiRootExpr.querySelector("[data-sel-species]");
          if (sel) sel.value = sp;
        }
        return applyNow();
      },
      setMaster(id, value) {
        exprState.masters[id] = Number(value) || 0;
        if (uiRootExpr) {
          const inp = uiRootExpr.querySelector(`input[data-master="${id}"]`);
          if (inp) inp.value = String(exprState.masters[id]);
          const lbl = uiRootExpr.querySelector(`[data-mval="${id}"]`);
          if (lbl) lbl.textContent = `${exprState.masters[id]}%`;
        }
        return applyNow();
      },
      setFine(id, value) {
        exprState.fine[id] = Number(value) || 0;
        if (uiRootExpr) {
          const inp = uiRootExpr.querySelector(`input[data-fine="${id}"]`);
          if (inp) inp.value = String(exprState.fine[id]);
          const lbl = uiRootExpr.querySelector(`[data-fval="${id}"]`);
          if (lbl) lbl.textContent = `${exprState.fine[id]}`;
        }
        return applyNow();
      },
      setHead(id, value) {
        exprState.head[id] = Number(value) || 0;
        if (uiRootCranial) {
          const inp = uiRootCranial.querySelector(`input[data-head="${id}"]`);
          if (inp) inp.value = String(exprState.head[id]);
          const lbl = uiRootCranial.querySelector(`[data-hval="${id}"]`);
          if (lbl) lbl.textContent = `${exprState.head[id]}`;
        }
        return applyNow();
      },
      getMeshes() { return babylonMeshes; },
      getPack() { return pack; },
    };
  }

  return {
    MASTER_LIST,
    FACS_GROUPS,
    resolveSpeciesProfile,
    evaluateExpressions,
    evaluateHeadPack,
    createStudioHeadController,
  };
});
