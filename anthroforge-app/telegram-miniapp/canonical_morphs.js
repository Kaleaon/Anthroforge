/* Shared Babylon.js canonical morph loader & 60 FPS GPU influence controller.
 *
 * Used by both anthroforge-app/telegram-miniapp/index.html and
 * anthroforge-v2/anthroforge_3d_pro_v2.html. Loads static per-base web bundles
 * (<bundleBasePath>/makehuman_hm08.registry.json + makehuman_hm08.morphs.glb),
 * evaluates couplings locally via AFCouplings, drives Babylon MorphTargetManager
 * influences without backend calls, and displays coupled attenuation, safe-range
 * warnings, provenance badges, and unapplied-slider badges.
 */
(function (global) {
  'use strict';

  var DRIVER_SLIDERS = [
    'body.muscle',
    'body.tissue.level',
    'body.distribution'
  ];

  function createCanonicalMorphController(options) {
    var opts = options || {};
    var bundleBasePath = (opts.bundleBasePath || 'web-bundles').replace(/\/+$/, '');
    var baseId = opts.baseId || 'makehuman_hm08';
    var getScene = opts.getScene || function () { return global.scene || null; };
    var getState = opts.getState || function () { return global.state || null; };
    var getProceduralRoot = opts.getProceduralRoot || function () { return global.avatarRoot || null; };
    var toast = opts.toast || function () {};

    var registry = null;
    var morphMeshes = [];
    var targetByName = Object.create(null);
    var canonicalRoot = null;
    var active = false;
    var loading = false;
    var sliderValues = Object.create(null);
    var lastEval = null;
    var lastMorphRes = null;
    var lastFrameMs = 0;

    function getCouplings() {
      return opts.couplings || global.AFCouplings || null;
    }

    var hiddenSceneMeshes = [];

    function isStageMesh(mesh) {
      var n = (mesh && mesh.name ? String(mesh.name) : '').toLowerCase();
      return (
        n.indexOf('pedestal') >= 0 ||
        n.indexOf('ring') >= 0 ||
        n.indexOf('ground') >= 0 ||
        n.indexOf('floor') >= 0 ||
        n.indexOf('grid') >= 0 ||
        n.indexOf('stage') >= 0 ||
        n.indexOf('sky') >= 0 ||
        n.indexOf('backdrop') >= 0 ||
        n.indexOf('plinth') >= 0 ||
        n.indexOf('turntable') >= 0
      );
    }

    function setProceduralVisible(visible) {
      var root = getProceduralRoot();
      if (root) {
        if (typeof root.setEnabled === 'function') {
          root.setEnabled(visible);
        }
        if (typeof root.getChildMeshes === 'function') {
          root.getChildMeshes().forEach(function (m) {
            m.isVisible = visible;
          });
        }
      }
      var scene = getScene();
      if (!scene || !Array.isArray(scene.meshes)) return;
      if (!visible) {
        hiddenSceneMeshes = [];
        scene.meshes.forEach(function (m) {
          if (!m || morphMeshes.indexOf(m) >= 0 || isStageMesh(m)) return;
          if (m.isVisible) {
            hiddenSceneMeshes.push(m);
            m.isVisible = false;
          }
        });
      } else {
        hiddenSceneMeshes.forEach(function (m) {
          if (m && !m.isDisposed()) m.isVisible = true;
        });
        hiddenSceneMeshes = [];
      }
    }

    function indexMorphTargets(meshes, targetNames) {
      targetByName = Object.create(null);
      for (var i = 0; i < meshes.length; i++) {
        var mesh = meshes[i];
        var mtm = mesh && mesh.morphTargetManager;
        if (!mtm) continue;
        var count = mtm.numTargets || 0;
        for (var j = 0; j < count; j++) {
          var tgt = mtm.getTarget(j);
          if (!tgt) continue;
          var tname = (tgt.name && tgt.name !== ('target' + j))
            ? tgt.name
            : (targetNames && targetNames[j]) || tgt.name || ('target' + j);
          targetByName[tname] = tgt;
        }
      }
    }

    function collectRawSlidersFromState() {
      var raw = {};
      var st = getState();
      if (st && st.coreSliders && typeof st.coreSliders === 'object') {
        Object.keys(st.coreSliders).forEach(function (k) {
          var v = Number(st.coreSliders[k]);
          if (isFinite(v) && Math.abs(v) >= 1e-12) raw[k] = v;
        });
      }
      // Also merge any canonical UI overrides
      Object.keys(sliderValues).forEach(function (k) {
        var v = Number(sliderValues[k]);
        if (isFinite(v)) {
          if (Math.abs(v) < 1e-12) delete raw[k];
          else raw[k] = v;
        }
      });
      return raw;
    }

    function applyInfluencesNow() {
      if (!registry) return null;
      var couplings = getCouplings();
      if (!couplings) return null;

      var t0 = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
      var raw = collectRawSlidersFromState();
      var eff = couplings.evaluateEffectiveVector(registry.sliders, registry.couplings, raw);
      var mres = couplings.computeMorphTargetInfluences(eff.sliders, registry);

      // Update Babylon GPU morph target influences in place
      var tnames = Object.keys(mres.influences);
      for (var i = 0; i < tnames.length; i++) {
        var name = tnames[i];
        var tgt = targetByName[name];
        if (tgt) {
          tgt.influence = mres.influences[name];
        }
      }
      var t1 = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
      lastFrameMs = t1 - t0;
      lastEval = eff;
      lastMorphRes = mres;

      renderReadouts(eff, mres);
      return { effective: eff, morphs: mres, elapsedMs: lastFrameMs };
    }

    function renderReadouts(eff, mres) {
      var doc = global.document;
      if (!doc) return;

      var timingEl = doc.getElementById('af-canon-timing');
      if (timingEl) {
        timingEl.textContent = lastFrameMs.toFixed(2) + ' ms • ' +
          Object.keys(targetByName).length + ' GPU morphs';
      }

      var derivedEl = doc.getElementById('af-canon-derived');
      if (derivedEl && eff && eff.derived) {
        var parts = [];
        if (eff.derived['tissue.level'] !== undefined) {
          parts.push('tissue=' + eff.derived['tissue.level'].toFixed(2));
        }
        if (eff.derived['power_belly.core_share'] !== undefined) {
          parts.push('core=' + (eff.derived['power_belly.core_share'] * 100).toFixed(0) + '%');
        }
        Object.keys(eff.derived).forEach(function (k) {
          if (k.indexOf('attenuation.') === 0) {
            parts.push(k.replace('attenuation.body.definition.', 'att.') + '=' + eff.derived[k].toFixed(2));
          }
        });
        derivedEl.textContent = parts.length ? parts.join(' • ') : 'Neutral coupling state';
      }

      var provEl = doc.getElementById('af-canon-provenance');
      if (provEl && mres && mres.provenance) {
        if (mres.provenance.clean_stamp_eligible) {
          provEl.textContent = 'Provenance: build-tier (clean stamp eligible)';
          provEl.className = 'text-[10px] font-mono-code px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30';
        } else {
          provEl.textContent = 'Study-only (' + mres.provenance.study_only_sliders.length + ' slider' +
            (mres.provenance.study_only_sliders.length === 1 ? '' : 's') + ' — clean stamp refused)';
          provEl.className = 'text-[10px] font-mono-code px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-500/40';
        }
      }

      var warnEl = doc.getElementById('af-canon-warnings');
      if (warnEl) {
        var allWarns = [].concat(eff ? eff.warnings : [], mres ? mres.warnings : []);
        warnEl.innerHTML = '';
        if (allWarns.length) {
          warnEl.classList.remove('hidden');
          allWarns.slice(0, 4).forEach(function (w) {
            var div = doc.createElement('div');
            div.className = 'text-[10px] text-amber-200 bg-amber-500/15 border border-amber-500/30 rounded px-2 py-1';
            div.textContent = '⚠ ' + (w.message || String(w));
            warnEl.appendChild(div);
          });
        } else {
          warnEl.classList.add('hidden');
        }
      }

      var unappliedEl = doc.getElementById('af-canon-unapplied');
      if (unappliedEl && mres) {
        unappliedEl.innerHTML = '';
        if (mres.unapplied.length) {
          unappliedEl.classList.remove('hidden');
          var hdr = doc.createElement('div');
          hdr.className = 'text-[10px] font-semibold text-amber-300 mb-1';
          hdr.textContent = 'Recorded (no ' + baseId + ' geometry yet): ' + mres.unapplied.length;
          unappliedEl.appendChild(hdr);
          var wrap = doc.createElement('div');
          wrap.className = 'flex flex-wrap gap-1';
          mres.unapplied.slice(0, 12).forEach(function (sid) {
            var badge = doc.createElement('span');
            badge.className = 'af-unapplied-badge text-[9px] font-mono-code px-1.5 py-0.5 rounded bg-slate-800 text-amber-200 border border-amber-500/30';
            badge.textContent = sid;
            wrap.appendChild(badge);
          });
          if (mres.unapplied.length > 12) {
            var more = doc.createElement('span');
            more.className = 'text-[9px] font-mono-code px-1.5 py-0.5 rounded bg-slate-800 text-slate-400';
            more.textContent = '+' + (mres.unapplied.length - 12) + ' more';
            wrap.appendChild(more);
          }
          unappliedEl.appendChild(wrap);
        } else {
          unappliedEl.classList.add('hidden');
        }
      }
    }

    function renderSlidersUI() {
      var doc = global.document;
      var container = doc && doc.getElementById('af-canon-sliders');
      if (!container || !registry) return;
      container.innerHTML = '';

      var sliderById = Object.create(null);
      (registry.sliders || []).forEach(function (s) { sliderById[s.id] = s; });

      var orderedIds = [];
      (registry.instanced_sliders || []).forEach(function (sid) { orderedIds.push(sid); });
      DRIVER_SLIDERS.forEach(function (sid) {
        if (orderedIds.indexOf(sid) < 0 && sliderById[sid]) orderedIds.push(sid);
      });

      orderedIds.forEach(function (sid) {
        var rec = sliderById[sid];
        if (!rec) return;
        var rng = rec.range || { min: 0, max: 1, default: 0 };
        var cur = (sid in sliderValues) ? sliderValues[sid] : (rng.default || 0);
        var row = doc.createElement('div');
        row.className = 'space-y-0.5';

        var top = doc.createElement('div');
        top.className = 'flex items-center justify-between text-[11px]';

        var lbl = doc.createElement('span');
        lbl.className = 'text-slate-200 truncate pr-2';
        lbl.textContent = rec.label || sid;
        if (!rec.has_geometry) {
          var drvTag = doc.createElement('span');
          drvTag.className = 'ml-1 text-[9px] font-mono-code px-1 rounded bg-cyan-500/15 text-cyan-300 border border-cyan-500/30';
          drvTag.textContent = 'driver';
          lbl.appendChild(drvTag);
        }

        var valSpan = doc.createElement('span');
        valSpan.className = 'font-mono-code text-cyan-300 shrink-0';
        valSpan.id = 'af-canon-val-' + sid.replace(/[^a-zA-Z0-9_-]/g, '_');
        valSpan.textContent = Number(cur).toFixed(2);

        top.appendChild(lbl);
        top.appendChild(valSpan);

        var input = doc.createElement('input');
        input.type = 'range';
        input.min = String(rng.min);
        input.max = String(rng.max);
        input.step = '0.01';
        input.value = String(cur);
        input.className = 'w-full';
        input.setAttribute('data-canon-slider', sid);
        input.addEventListener('input', function () {
          var v = parseFloat(input.value);
          sliderValues[sid] = v;
          var st = getState();
          if (st && st.coreSliders) {
            if (Math.abs(v) < 1e-12) delete st.coreSliders[sid];
            else st.coreSliders[sid] = v;
          }
          valSpan.textContent = v.toFixed(2);
          applyInfluencesNow();
        });

        row.appendChild(top);
        row.appendChild(input);
        container.appendChild(row);
      });
    }

    function syncSlidersFromState() {
      var st = getState();
      var core = (st && st.coreSliders) || {};
      sliderValues = Object.create(null);
      Object.keys(core).forEach(function (k) {
        sliderValues[k] = Number(core[k]);
      });
      var doc = global.document;
      if (doc) {
        doc.querySelectorAll('[data-canon-slider]').forEach(function (inp) {
          var sid = inp.getAttribute('data-canon-slider');
          var v = (sid in sliderValues) ? sliderValues[sid] : 0;
          inp.value = String(v);
          var valEl = doc.getElementById('af-canon-val-' + sid.replace(/[^a-zA-Z0-9_-]/g, '_'));
          if (valEl) valEl.textContent = Number(v).toFixed(2);
        });
      }
      if (registry) applyInfluencesNow();
    }

    async function loadCanonicalBundle() {
      if (loading) return null;
      if (registry && morphMeshes.length) {
        setActive(true);
        return applyInfluencesNow();
      }
      loading = true;
      var statusEl = global.document && global.document.getElementById('af-canon-status');
      if (statusEl) statusEl.textContent = 'Loading ' + baseId + ' morph bundle…';
      try {
        var regUrl = bundleBasePath + '/' + baseId + '.registry.json';
        var resp = await fetch(regUrl);
        if (!resp.ok) throw new Error('HTTP ' + resp.status + ' loading ' + regUrl);
        registry = await resp.json();

        var scene = getScene();
        if (typeof opts.ensureLoaders === 'function') {
          await opts.ensureLoaders();
        }
        if (!scene || typeof BABYLON === 'undefined' || !BABYLON.SceneLoader) {
          throw new Error('Babylon.js SceneLoader not ready');
        }
        var glbFile = registry.glb || (baseId + '.morphs.glb');
        var result = await BABYLON.SceneLoader.ImportMeshAsync(
          '',
          bundleBasePath + '/',
          glbFile,
          scene,
          null,
          '.glb'
        );

        morphMeshes.forEach(function (m) { if (m && m.dispose) m.dispose(); });
        morphMeshes = result.meshes || [];
        canonicalRoot = morphMeshes[0] || null;
        if (canonicalRoot) {
          canonicalRoot.position = new BABYLON.Vector3(0, 0, 0);
          canonicalRoot.computeWorldMatrix(true);
          morphMeshes.forEach(function (m) {
            if (m && m.computeWorldMatrix) m.computeWorldMatrix(true);
          });
          if (typeof canonicalRoot.getHierarchyBoundingVectors === 'function') {
            var bounds = canonicalRoot.getHierarchyBoundingVectors(true);
            if (bounds && bounds.min && isFinite(bounds.min.y)) {
              canonicalRoot.position.y = -bounds.min.y;
            }
          }
        }
        // Apply clean studio PBR material to canonical body mesh
        var mat = new BABYLON.PBRMetallicRoughnessMaterial('af_canon_mat', scene);
        mat.baseColor = new BABYLON.Color3(0.66, 0.62, 0.58);
        mat.metallic = 0.0;
        mat.roughness = 0.72;
        morphMeshes.forEach(function (m) {
          if (m && m.getTotalVertices && m.getTotalVertices() > 0) {
            m.material = mat;
          }
        });

        indexMorphTargets(morphMeshes, registry.target_names || []);
        renderSlidersUI();
        syncSlidersFromState();
        setActive(true);

        if (statusEl) {
          statusEl.textContent = 'Active: ' + baseId + ' (' + Object.keys(targetByName).length + ' morph targets)';
        }
        var lblMode = global.document && global.document.getElementById('lbl-mesh-mode');
        if (lblMode) lblMode.textContent = 'Canonical ' + baseId + ' • GPU Morphs';
        toast('✅ Loaded canonical ' + baseId + ' morph bundle');
        return applyInfluencesNow();
      } catch (err) {
        if (statusEl) statusEl.textContent = 'Error: ' + (err && err.message ? err.message : String(err));
        toast('⚠️ Canonical bundle load failed: ' + (err && err.message ? err.message : String(err)));
        return null;
      } finally {
        loading = false;
      }
    }

    function setActive(enable) {
      active = !!enable;
      morphMeshes.forEach(function (m) {
        if (m && m.setEnabled) m.setEnabled(active);
        if (m && typeof m.isVisible === 'boolean') m.isVisible = active;
      });
      setProceduralVisible(!active);
      var btn = global.document && global.document.getElementById('btn-toggle-canonical-morphs');
      if (btn) {
        btn.textContent = active ? 'Switch to Procedural Rig' : 'Load Canonical hm08 Morphs';
      }
    }

    function mountPanel() {
      var doc = global.document;
      if (!doc) return;
      var host = doc.getElementById('rtab-content-morphs');
      if (!host || doc.getElementById('af-canonical-morphs-card')) return;

      var card = doc.createElement('div');
      card.id = 'af-canonical-morphs-card';
      card.className = 'bg-slate-900/90 border border-cyan-500/40 rounded-lg p-2.5 space-y-2 mb-2';
      card.innerHTML =
        '<div class="flex items-center justify-between gap-2">' +
          '<h3 class="text-xs font-bold uppercase tracking-wider text-cyan-300">Canonical Morphs (hm08)</h3>' +
          '<span id="af-canon-timing" class="text-[9px] font-mono-code text-emerald-300">Ready</span>' +
        '</div>' +
        '<div class="flex items-center gap-2">' +
          '<button type="button" id="btn-toggle-canonical-morphs" class="flex-1 py-1.5 px-2.5 rounded text-xs font-semibold bg-cyan-500/20 text-cyan-200 border border-cyan-400/50 hover:bg-cyan-500/30 transition">Load Canonical hm08 Morphs</button>' +
        '</div>' +
        '<div id="af-canon-status" class="text-[10px] text-slate-400">Local JS couplings + GPU float32 morph targets (zero backend calls).</div>' +
        '<div id="af-canon-provenance" class="text-[10px] font-mono-code text-slate-400"></div>' +
        '<div id="af-canon-derived" class="text-[10px] font-mono-code text-slate-300"></div>' +
        '<div id="af-canon-warnings" class="hidden space-y-1"></div>' +
        '<div id="af-canon-unapplied" class="hidden p-1.5 rounded bg-slate-950/80 border border-amber-500/30"></div>' +
        '<div id="af-canon-sliders" class="space-y-2 pt-1"></div>';

      host.insertBefore(card, host.firstChild);

      var btn = doc.getElementById('btn-toggle-canonical-morphs');
      if (btn) {
        btn.addEventListener('click', function () {
          if (!active) loadCanonicalBundle();
          else setActive(false);
        });
      }
    }

    return {
      mountPanel: mountPanel,
      loadCanonicalBundle: loadCanonicalBundle,
      setActive: setActive,
      syncSlidersFromState: syncSlidersFromState,
      applyInfluencesNow: applyInfluencesNow,
      setSliderValue: function (sid, val) {
        var num = Number(val);
        sliderValues[sid] = num;
        var st = getState();
        if (st && st.coreSliders) {
          if (Math.abs(num) < 1e-12) delete st.coreSliders[sid];
          else st.coreSliders[sid] = num;
        }
        var doc = global.document;
        if (doc) {
          var inp = doc.querySelector('[data-canon-slider="' + sid + '"]');
          if (inp) inp.value = String(num);
          var valEl = doc.getElementById('af-canon-val-' + sid.replace(/[^a-zA-Z0-9_-]/g, '_'));
          if (valEl) valEl.textContent = num.toFixed(2);
        }
        return applyInfluencesNow();
      },
      getDiagnostics: function () {
        return {
          active: active,
          baseId: baseId,
          loaded: !!registry,
          targetNames: Object.keys(targetByName),
          lastFrameMs: lastFrameMs,
          lastEval: lastEval,
          lastMorphRes: lastMorphRes
        };
      }
    };
  }

  var api = {
    createCanonicalMorphController: createCanonicalMorphController
  };
  global.AFCanonicalMorphs = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
