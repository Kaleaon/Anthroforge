/* AnthroForge Shared Static Web-Pack Loader & Live Morph Driver.
 *
 * Replaces duplicated procedural CreateRibbon loft builders across both
 * telegram-miniapp/index.html and anthroforge-v2/anthroforge_3d_pro_v2.html
 * for authored base bodies (makehuman_hm08, makehuman_hm08_masculine),
 * canonical head (neutral_base_head_v5), and build-tier modular parts.
 *
 * Features:
 *   1. Loads static GLB web packs into a single 36-bone avatarSkeleton
 *      aligned to AFLibraryBundle.rig (CONTRACT_BONES, 0.0 seam divergence).
 *   2. Evaluates slider couplings in pure JS via window.AFCouplings and
 *      drives Babylon MorphTargetManager influences (LIN + SAG + regional
 *      head morphs) live without rebuilding or disposing meshes.
 *   3. Clearly marks vocabulary-only sliders in Studio UI and labels any
 *      unauthored fantasy/cyber procedural fallbacks as Preview Scaffolding.
 *   4. Enforces explicit adult_content_enabled gating (default false) on
 *      pelvis.genital / adult-only modules in UI selection and exports.
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.AFStudioLoader = factory();
  }
}(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  var glbBufferCache = new Map();
  var substratePackCache = new Map();
  var cachedSliderGroups = null;
  var mountedSlots = new Map();
  var slotTokens = new Map();
  var pendingSpecs = new Map();
  var lastBodyMaskKey = null;
  var lastCoatColorSig = null;
  var initialized = false;
  var ctx = null;
  var lastCouplingEval = null;
  var liveSliderBuildCount = 0;
  var lastBuiltHeadSlot = null;

  var AUTHORED_SLOT_ORDER = [
    'body', 'head', 'ears', 'cheekTufts', 'chestRuff', 'earTufts',
    'handL', 'handR', 'legL', 'legR', 'tail'
  ];

  var SCAFFOLDING_SLOT_ORDER = [
    'scaff:head', 'scaff:ears', 'scaff:torso', 'scaff:armL', 'scaff:armR',
    'scaff:legL', 'scaff:legR', 'scaff:wings', 'scaff:tail', 'scaff:pelvis'
  ];

  var SLOT_ORDER = AUTHORED_SLOT_ORDER.concat(SCAFFOLDING_SLOT_ORDER);

  var UI_SLOT_EXPANSION = {
    body: ['body'],
    head: ['head', 'scaff:head'],
    ears: ['ears', 'scaff:ears', 'head', 'earTufts'],
    torso: ['body', 'scaff:torso'],
    armL: ['handL', 'scaff:armL'],
    armR: ['handR', 'scaff:armR'],
    handL: ['handL'],
    handR: ['handR'],
    legL: ['legL', 'scaff:legL'],
    legR: ['legR', 'scaff:legR'],
    wings: ['scaff:wings'],
    tail: ['tail', 'scaff:tail'],
    pelvis: ['scaff:pelvis'],
    cheekTufts: ['cheekTufts'],
    chestRuff: ['chestRuff'],
    earTufts: ['earTufts']
  };

  // Regional head morph presets per species (seam-safe morph targets on neutral_base_head_v5)
  var SPECIES_HEAD_MORPHS = {
    fennec: {
      'head.cranium.width': 0.12,
      'head.cranium.height': 0.05,
      'head.muzzle.length': -0.18,
      'head.muzzle.width': -0.28,
      'head.muzzle.depth': -0.15,
      'head.jaw.width': -0.22,
      'head.cheek.width': 0.20,
      'head.brow.projection': -0.10
    },
    wolf: {
      'head.cranium.width': 0.08,
      'head.cranium.height': 0.08,
      'head.muzzle.length': 0.36,
      'head.muzzle.width': 0.10,
      'head.muzzle.depth': 0.14,
      'head.jaw.width': 0.16,
      'head.cheek.width': 0.18,
      'head.brow.projection': 0.24
    },
    dragon: {
      'head.cranium.width': 0.16,
      'head.cranium.height': 0.12,
      'head.muzzle.length': 0.55,
      'head.muzzle.width': 0.22,
      'head.muzzle.depth': 0.28,
      'head.jaw.width': 0.32,
      'head.cheek.width': 0.10,
      'head.brow.projection': 0.52
    },
    gryphon: {
      'head.cranium.width': 0.06,
      'head.cranium.height': 0.14,
      'head.muzzle.length': 0.22,
      'head.muzzle.width': -0.34,
      'head.muzzle.depth': 0.18,
      'head.jaw.width': -0.20,
      'head.cheek.width': 0.14,
      'head.brow.projection': 0.30
    },
    leopard: {
      'head.cranium.width': 0.22,
      'head.cranium.height': 0.04,
      'head.muzzle.length': -0.12,
      'head.muzzle.width': 0.24,
      'head.muzzle.depth': 0.08,
      'head.jaw.width': 0.24,
      'head.cheek.width': 0.32,
      'head.brow.projection': 0.12
    },
    protogen: {}
  };

  var HEAD_PART_TO_SPECIES = {
    head_fennec: 'fennec',
    head_wolf: 'wolf',
    head_dragon: 'dragon',
    head_gryphon: 'gryphon',
    head_leopard: 'leopard',
    head_protogen: 'protogen'
  };

  // Instanced body morph presets per organic torso card (makehuman_hm08 targets)
  var TORSO_MORPH_PRESETS = {
    torso_lithe: {
      'body.definition.flat_abs': 0.15
    },
    torso_athletic: {
      'body.build.muscle': 0.35,
      'body.build.chest_width': 0.25,
      'body.definition.flat_abs': 0.40,
      'body.definition.pecs_crease': 0.35,
      'body.definition.back': 0.30,
      'body.definition.traps_valleys': 0.25
    },
    torso_dragon: {
      'body.build.bara_strongman': 0.35,
      'body.build.muscle': 0.55,
      'body.build.chest_width': 0.50,
      'body.neck.mass': 0.45,
      'body.definition.pecs_crease': 0.45,
      'body.definition.back': 0.45,
      'body.belly.protrusion': 0.12
    },
    torso_gryphon: {
      'body.build.chest_width': 0.60,
      'body.build.muscle': 0.25,
      'body.neck.mass': 0.30,
      'body.definition.pecs_crease': 0.55,
      'body.definition.traps_valleys': 0.40,
      'body.definition.flat_abs': 0.25
    }
  };

  // Species scale & pose multipliers for non-dragon ears on shared ear_canine_upright GLBs
  var EAR_SPECIES_PRESETS = {
    ears_fennec: {
      scale: [1.35, 1.55, 1.25],
      rotL: [0.06, 0.14, -0.22],
      rotR: [0.06, -0.14, 0.22]
    },
    ears_wolf: {
      scale: [1.0, 1.08, 1.0],
      rotL: [0.0, 0.0, 0.0],
      rotR: [0.0, 0.0, 0.0]
    },
    ears_gryphon: {
      scale: [0.85, 1.28, 1.15],
      rotL: [-0.28, -0.18, -0.26],
      rotR: [-0.28, 0.18, 0.26]
    },
    ears_leopard: {
      scale: [0.95, 0.72, 0.90],
      rotL: [0.04, 0.10, -0.16],
      rotR: [0.04, -0.10, 0.16]
    }
  };

  // Species scale & pose multipliers for organic tails on shared tail_canine_bushy GLB
  var TAIL_SPECIES_PRESETS = {
    tail_fennec: {
      scale: [1.32, 1.32, 1.18],
      rot: [0.12, 0.0, 0.0]
    },
    tail_wolf: {
      scale: [1.0, 1.0, 1.0],
      rot: [0.0, 0.0, 0.0]
    },
    tail_leopard: {
      scale: [0.76, 0.76, 1.48],
      rot: [-0.14, 0.0, 0.0]
    }
  };

  var SPECIES_DEFAULT_TUFT_ACCESSORIES = {
    fennec: { cheekTufts: false, chestRuff: true, earTufts: true },
    wolf: { cheekTufts: true, chestRuff: true, earTufts: false },
    leopard: { cheekTufts: true, chestRuff: false, earTufts: false },
    gryphon: { cheekTufts: false, chestRuff: true, earTufts: true },
    dragon: { cheekTufts: false, chestRuff: false, earTufts: false },
    protogen: { cheekTufts: false, chestRuff: false, earTufts: false }
  };

  // Dedicated authored GLB packs & base-body/empty defaults
  var AUTHORED_PART_IDS = new Set([
    'ears_dragon',
    'arm_paw', 'arm_muscular',
    'leg_digitigrade', 'leg_plantigrade', 'paw_foot_digi',
    'wing_none',
    'tail_none',
    'pelvis_smooth',
    'fur_cheek_tufts', 'fur_chest_ruff', 'fur_ear_tufts',
    'ear_canine_upright', 'horns_curved_pair', 'tail_canine_bushy'
  ]);

  // Morph-driven or scale-driven species variants on shared base/canine GLBs
  var MORPH_PRESET_PART_IDS = new Set([
    'head_fennec', 'head_wolf', 'head_dragon', 'head_gryphon', 'head_leopard',
    'torso_lithe', 'torso_athletic', 'torso_dragon', 'torso_gryphon',
    'ears_fennec', 'ears_wolf', 'ears_gryphon', 'ears_leopard',
    'tail_fennec', 'tail_wolf', 'tail_leopard'
  ]);

  var ADULT_ONLY_PART_IDS = new Set([
    'pelvis_bulge', 'pelvis_canine', 'pelvis_draconic', 'pelvis_equine'
  ]);

  // Featured canonical coupled sliders exposed directly in Studio UI
  var FEATURED_CANONICAL_SLIDERS = [
    {
      id: 'body.build.bara_strongman',
      label: 'Bara Strongman Build (Combined Morph)',
      min: 0, max: 1, step: 0.01,
      hint: 'Instanced strongman muscle + chest_width + tissue cell'
    },
    {
      id: 'body.definition.dial',
      label: 'Tissue / Definition Dial (Coupled Driver)',
      min: 0, max: 1, step: 0.01,
      hint: 'Couples → tissue.level + abs, pecs, traps, back definition'
    },
    {
      id: 'body.tissue.level',
      label: 'Overall Soft Tissue (Attenuation & Show-Through)',
      min: 0, max: 1, step: 0.01,
      hint: 'Drives regional tissue softening & show-through multipliers'
    },
    {
      id: 'body.distribution',
      label: 'Mass Distribution (-1 Pear .. +1 Big-Chest)',
      min: -1, max: 1, step: 0.01,
      hint: 'Shifts regional tissue & muscle weights across macro bands'
    }
  ];

  function getBundle() {
    return (typeof window !== 'undefined' && window.AFLibraryBundle) || null;
  }

  function getBodyComposer() {
    return (typeof window !== 'undefined' && window.AFBodyComposer) || null;
  }

  function getSliderGroupsMap() {
    if (cachedSliderGroups) return cachedSliderGroups;
    var map = Object.create(null);
    var bundle = getBundle();
    if (bundle && Array.isArray(bundle.sliders)) {
      for (var i = 0; i < bundle.sliders.length; i++) {
        var s = bundle.sliders[i];
        if (s && s.id) map[s.id] = s.group || '';
      }
      cachedSliderGroups = map;
    }
    return map;
  }

  function getPackBaseDir() {
    if (typeof window !== 'undefined' && typeof window.AF_PACK_BASE_DIR === 'string') {
      return window.AF_PACK_BASE_DIR.replace(/\/+$/, '');
    }
    return '.';
  }

  function resolvePackUrl(relPath) {
    var base = getPackBaseDir();
    var clean = String(relPath || '').replace(/^\/+/, '');
    return base ? (base + '/' + clean) : clean;
  }

  function fetchGlbBuffer(relPath) {
    var url = resolvePackUrl(relPath);
    if (!glbBufferCache.has(url)) {
      var p = fetch(url).then(function (resp) {
        if (!resp.ok) {
          throw new Error('Failed to load static pack ' + url + ' (' + resp.status + ')');
        }
        return resp.arrayBuffer();
      });
      glbBufferCache.set(url, p);
    }
    return glbBufferCache.get(url);
  }

  function fetchSubstratePack(bodySpec) {
    var composer = getBodyComposer();
    if (!composer || !bodySpec || !bodySpec.substrates || !bodySpec.substrates.bin) {
      return Promise.resolve(null);
    }
    var url = resolvePackUrl(bodySpec.substrates.bin);
    if (!substratePackCache.has(url)) {
      var meta = bodySpec.substrates;
      var p = fetch(url)
        .then(function (resp) {
          if (!resp.ok) {
            throw new Error('Failed to load substrate pack ' + url + ' (' + resp.status + ')');
          }
          return resp.arrayBuffer();
        })
        .then(function (ab) {
          return composer.parseSubstratePack(ab, meta);
        })
        .catch(function (err) {
          if (typeof console !== 'undefined' && console.warn) {
            console.warn('[AFStudioLoader] Substrate pack unavailable, falling back to GPU morph targets:', err && err.message ? err.message : err);
          }
          substratePackCache.delete(url);
          return null;
        });
      substratePackCache.set(url, p);
    }
    return substratePackCache.get(url);
  }

  function clamp(val, lo, hi) {
    return val < lo ? lo : (val > hi ? hi : val);
  }

  function isPartAdultOnly(partId) {
    if (ADULT_ONLY_PART_IDS.has(partId)) return true;
    var bundle = getBundle();
    if (bundle && Array.isArray(bundle.parts)) {
      for (var i = 0; i < bundle.parts.length; i++) {
        if (bundle.parts[i].id === partId && bundle.parts[i].adult_only) return true;
      }
    }
    return false;
  }

  function isPartAuthored(partId) {
    return AUTHORED_PART_IDS.has(partId);
  }

  function isPartMorphPreset(partId) {
    return MORPH_PRESET_PART_IDS.has(partId);
  }

  function resolveHeadSpecies(state) {
    var headId = state && state.equipped && state.equipped.head;
    if (headId && HEAD_PART_TO_SPECIES[headId]) {
      return HEAD_PART_TO_SPECIES[headId];
    }
    return (state && state.activeSpecies) || 'fennec';
  }

  function resolveBodySpec(baseBodyKey) {
    var bundle = getBundle();
    if (!bundle || !bundle.bases || !bundle.bases.bodies) return null;
    var aliases = bundle.bases.body_aliases || {};
    var bodyId = aliases[baseBodyKey] || baseBodyKey || 'makehuman_hm08';
    return bundle.bases.bodies[bodyId] || bundle.bases.bodies.makehuman_hm08 || null;
  }

  function alignCanonicalRig() {
    if (!ctx) return;
    var bundle = getBundle();
    if (!bundle || !bundle.rig || !bundle.rig.local_translations) return;

    var localTranslations = bundle.rig.local_translations;
    ctx.BONE_HIERARCHY.forEach(function (def) {
      var lt = localTranslations[def.name];
      if (lt) {
        def.pos = [lt[0], lt[1], lt[2]];
      }
      var node = ctx.rigNodes[def.name];
      if (node) {
        // Name TransformNodes with exact CONTRACT_BONES names so Babylon GLB export
        // emits 36/36 contract-compliant joint names.
        node.name = def.name;
        node.rotation.set(0, 0, 0);
        node.rotationQuaternion = null;
        node.scaling.set(1, 1, 1);
        if (lt) {
          node.position.set(lt[0], lt[1], lt[2]);
        }
      }
    });

    if (typeof ctx.refreshSkeletonBindPose === 'function') {
      ctx.refreshSkeletonBindPose();
    }
    if (ctx.sculptController && typeof ctx.sculptController.captureBindPoseMatrices === 'function') {
      ctx.sculptController.captureBindPoseMatrices();
    }

    // Ensure materials support glTF CCW / two-sided lighting cleanly without serializer warnings
    var mats = ctx.materials || {};
    Object.keys(mats).forEach(function (k) {
      var m = mats[k];
      if (m && m.backFaceCulling === false) {
        m.twoSidedLighting = true;
      }
    });

    if (ctx.camera) {
      ctx.camera.target.set(0, 0.92, 0);
      ctx.camera.radius = 2.95;
    }
  }

  function enrichCatalogAndTabs() {
    if (!ctx || !Array.isArray(ctx.PART_CATALOG)) return;

    // Add Fur Tufts category tab if not already present
    var catTabs = typeof document !== 'undefined' ? document.getElementById('category-tabs') : null;
    if (catTabs && !catTabs.querySelector('[data-cat="hair"]')) {
      var hairBtn = document.createElement('button');
      hairBtn.setAttribute('data-cat', 'hair');
      hairBtn.className = 'cat-tab px-2.5 py-1 rounded text-xs font-medium bg-slate-800/90 text-slate-300 hover:text-white shrink-0';
      hairBtn.textContent = 'Fur Tufts';
      var earsTab = catTabs.querySelector('[data-cat="ears"]');
      if (earsTab && earsTab.nextSibling) {
        catTabs.insertBefore(hairBtn, earsTab.nextSibling);
      } else {
        catTabs.appendChild(hairBtn);
      }
    }

    // Append build-tier fur/tuft accessory cards to PART_CATALOG once
    var extraCards = [
      {
        id: 'fur_cheek_tufts',
        slot: 'cheekTufts',
        category: 'hair',
        name: 'Stylised Cheek Tufts',
        species: 'Canine/Feline',
        badge: 'Authored GLB Pack',
        desc: 'Build-tier facial fur clumps skinned to Head & Jaw (fur_cheek_tufts.glb)',
        icon: '✨',
        isToggleAccessory: true
      },
      {
        id: 'fur_chest_ruff',
        slot: 'chestRuff',
        category: 'hair',
        name: 'Layered Chest Ruff',
        species: 'Universal',
        badge: 'Authored GLB Pack',
        desc: 'Build-tier neck.ruff fur clump fan skinned to Neck & Chest (fur_chest_ruff.glb)',
        icon: '🧣',
        isToggleAccessory: true
      },
      {
        id: 'fur_ear_tufts',
        slot: 'earTufts',
        category: 'hair',
        name: 'Inner-Ear Fur Tufts',
        species: 'Fennec/Lynx',
        badge: 'Authored GLB Pack',
        desc: 'Build-tier inner-ear fur clumps skinned to Ear_L, Ear_R & Head (fur_ear_tufts.glb)',
        icon: '🪶',
        isToggleAccessory: true
      }
    ];
    extraCards.forEach(function (card) {
      if (!ctx.PART_CATALOG.some(function (p) { return p.id === card.id; })) {
        ctx.PART_CATALOG.push(card);
      }
    });

    // Annotate every catalog part with authored vs morph preset vs preview scaffolding + adult gating
    ctx.PART_CATALOG.forEach(function (part) {
      part.adultOnly = !!(part.adultOnly || isPartAdultOnly(part.id));
      part.authoredPack = isPartAuthored(part.id);
      part.morphPreset = isPartMorphPreset(part.id);
      part.previewScaffolding = !part.authoredPack && !part.morphPreset;
      if (!part._origBadge) part._origBadge = part.badge;
      if (!part._origDesc) part._origDesc = part.desc;

      if (part.adultOnly) {
        part.badge = '18+ Adult • Scaffolding';
      } else if (part.authoredPack) {
        if (part.id === 'wing_none' || part.id === 'tail_none' || part.id === 'pelvis_smooth') {
          part.badge = part._origBadge;
        } else {
          part.badge = 'Authored GLB Pack';
        }
      } else if (part.morphPreset) {
        part.badge = 'Morph Preset';
      } else {
        part.badge = 'Preview Scaffolding';
        if (part.desc.indexOf('Preview scaffolding') < 0) {
          part.desc = '[Preview scaffolding blockout] ' + part._origDesc;
        }
      }
    });
  }

  function decoratePartCardsDom() {
    if (!ctx) return;
    var grid = document.getElementById('parts-grid');
    if (!grid) return;
    var cards = grid.querySelectorAll('.part-card');
    cards.forEach(function (card) {
      var partId = card.dataset.partId;
      var part = ctx.PART_CATALOG.find(function (p) { return p.id === partId; });
      if (!part) return;

      if (part.isToggleAccessory) {
        var on = !!(ctx.state.accessories && ctx.state.accessories[part.slot]);
        card.classList.toggle('equipped', on);
        var statusSpan = card.querySelector('.mt-2 span:last-child');
        if (statusSpan) {
          statusSpan.className = on ? 'text-amber-400 font-semibold' : 'text-slate-400';
          statusSpan.textContent = on ? '● Equipped' : 'Click to Toggle';
        }
      }

      var badgeEl = card.querySelector('span.font-mono-code');
      if (badgeEl) {
        if (part.adultOnly && !ctx.state.adultContentEnabled) {
          badgeEl.textContent = '🔒 18+ Adult Gated';
          badgeEl.className = 'text-[9px] font-mono-code px-1.5 py-0.5 rounded bg-rose-500/20 text-rose-300 border border-rose-500/40';
          card.style.opacity = '0.58';
        } else if (part.authoredPack && part.id !== 'wing_none' && part.id !== 'tail_none') {
          badgeEl.textContent = part.id === 'pelvis_smooth' ? 'SFW Default' : 'Authored GLB Pack';
          badgeEl.className = 'text-[9px] font-mono-code px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30';
          card.style.opacity = '1';
        } else if (part.morphPreset) {
          badgeEl.textContent = 'Morph Preset';
          badgeEl.className = 'text-[9px] font-mono-code px-1.5 py-0.5 rounded bg-cyan-500/15 text-cyan-300 border border-cyan-500/30';
          card.style.opacity = '1';
        } else if (part.previewScaffolding) {
          badgeEl.textContent = part.adultOnly ? '18+ Preview Blockout' : 'Preview Scaffolding';
          badgeEl.className = 'text-[9px] font-mono-code px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-500/40';
          card.style.opacity = '1';
        }
      }
    });
  }

  function syncAdultGateUI() {
    if (!ctx) return;
    var enabled = !!ctx.state.adultContentEnabled;
    var chk = document.getElementById('chk-adult-content');
    if (chk) chk.checked = enabled;

    var selPelvis = document.getElementById('sel-pelvis-addon');
    if (selPelvis) {
      Array.from(selPelvis.options).forEach(function (opt) {
        if (isPartAdultOnly(opt.value)) {
          if (!opt._baseText) opt._baseText = opt.textContent;
          opt.disabled = !enabled;
          opt.textContent = enabled ? opt._baseText : ('🔒 [18+ Locked] ' + opt._baseText);
        }
      });
      if (!enabled && isPartAdultOnly(ctx.state.equipped.pelvis)) {
        ctx.state.equipped.pelvis = 'pelvis_smooth';
      }
      selPelvis.value = ctx.state.equipped.pelvis || 'pelvis_smooth';
    }

    ['length', 'girth', 'knot', 'lift', 'curve', 'scrot'].forEach(function (s) {
      var rng = document.getElementById('rng-sos-' + s);
      if (rng) {
        rng.disabled = !enabled;
        rng.style.opacity = enabled ? '1' : '0.45';
      }
    });

    decoratePartCardsDom();
  }

  function injectStudioEnhancementPanels() {
    if (!ctx || typeof document === 'undefined') return;
    var morphTab = document.getElementById('rtab-content-morphs');
    if (!morphTab) return;

    // 1. Mark vocabulary-only BodySlide sliders directly in the BodySlide card
    var vocabOnlyBsd = [
      { id: 'val-bsd-samael', cid: 'body.himbo.lean' },
      { id: 'val-bsd-glutes', cid: 'body.himbo.legs_glutes' },
      { id: 'val-bsd-traps', cid: 'body.himbo.arms_traps' }
    ];
    vocabOnlyBsd.forEach(function (item) {
      var valEl = document.getElementById(item.id);
      if (valEl && valEl.parentElement && !valEl.parentElement.querySelector('.af-vocab-pill')) {
        var labelSpan = valEl.parentElement.querySelector('span:first-child');
        if (labelSpan) {
          var badge = document.createElement('span');
          badge.className = 'af-vocab-pill ml-1 px-1 py-0.5 rounded text-[9px] font-mono-code bg-amber-500/20 text-amber-300 border border-amber-500/30';
          badge.title = 'Vocabulary-only on current base (' + item.cid + '): saved to .afchar.json / AF1-, awaits authored .s3d morph target.';
          badge.textContent = 'Vocab-Only';
          labelSpan.appendChild(badge);
        }
      }
    });

    var instancedBsd = [
      { id: 'val-bsd-samson', cid: 'body.build.muscle' },
      { id: 'val-bsd-samuel', cid: 'body.belly.protrusion (LIN+SAG)' },
      { id: 'val-bsd-meaner', cid: 'head.brow.projection' }
    ];
    instancedBsd.forEach(function (item) {
      var valEl = document.getElementById(item.id);
      if (valEl && valEl.parentElement && !valEl.parentElement.querySelector('.af-inst-pill')) {
        var labelSpan = valEl.parentElement.querySelector('span:first-child');
        if (labelSpan) {
          var badge = document.createElement('span');
          badge.className = 'af-inst-pill ml-1 px-1 py-0.5 rounded text-[9px] font-mono-code bg-emerald-500/15 text-emerald-300 border border-emerald-500/30';
          badge.title = 'Live GLB Morph Target (' + item.cid + ')';
          badge.textContent = 'Live Morph';
          labelSpan.appendChild(badge);
        }
      }
    });

    // 2. Inject Canonical Core Coupled Sliders & Vocabulary Inspector Panel
    if (!document.getElementById('af-canonical-couplings-panel')) {
      var panel = document.createElement('div');
      panel.id = 'af-canonical-couplings-panel';
      panel.className = 'bg-slate-900/90 border border-emerald-500/40 rounded-lg p-2.5 space-y-2.5';

      var slidersHtml = FEATURED_CANONICAL_SLIDERS.map(function (s) {
        var safeId = s.id.replace(/\./g, '-');
        return (
          '<div>' +
            '<div class="flex justify-between items-center text-xs mb-0.5">' +
              '<span class="text-slate-200 font-medium">' + s.label + '</span>' +
              '<span id="val-core-' + safeId + '" class="font-mono-code text-emerald-300">0.00</span>' +
            '</div>' +
            '<input id="rng-core-' + safeId + '" data-canonical-id="' + s.id + '" type="range" ' +
              'min="' + s.min + '" max="' + s.max + '" step="' + s.step + '" value="0" class="w-full" />' +
            '<p class="text-[10px] text-slate-400">' + s.hint + '</p>' +
          '</div>'
        );
      }).join('');

      panel.innerHTML =
        '<div class="flex items-center justify-between gap-1">' +
          '<h3 class="text-xs font-bold uppercase tracking-wider text-emerald-300">Canonical Coupled Morphs (Live GPU)</h3>' +
          '<span id="lbl-active-pack-base" class="text-[9px] font-mono-code px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">makehuman_hm08</span>' +
        '</div>' +
        '<p class="text-[10px] text-slate-400">Evaluates <span class="font-mono-code text-cyan-300">couplings.js</span> in real time and updates Babylon <span class="font-mono-code text-amber-300">LIN + SAG</span> morph targets with zero mesh rebuilds.</p>' +
        '<div class="space-y-2">' + slidersHtml + '</div>' +
        '<label class="flex items-center justify-between gap-2 text-[11px] bg-slate-950/90 px-2 py-1.5 rounded border border-slate-800 cursor-pointer">' +
          '<span class="text-slate-300">Belly Contact Variant (<span class="font-mono-code text-cyan-300">contact__LIN</span>)</span>' +
          '<input type="checkbox" id="chk-belly-contact" class="rounded text-amber-500 focus:ring-0" />' +
        '</label>' +
        '<div id="af-coupling-readout" class="p-2 rounded bg-slate-950/95 border border-slate-800 text-[10px] font-mono-code text-slate-300 space-y-1"></div>' +
        '<div id="af-vocab-only-box" class="p-2 rounded bg-slate-950/95 border border-amber-500/30 text-[10px] space-y-1">' +
          '<div class="flex items-center justify-between">' +
            '<span class="font-semibold text-amber-300 uppercase tracking-wider">Vocabulary-Only Sliders</span>' +
            '<span id="lbl-vocab-only-count" class="font-mono-code text-slate-400">0 active</span>' +
          '</div>' +
          '<p id="lbl-vocab-only-list" class="text-slate-400 font-mono-code leading-tight">Saved in .afchar.json / AF1-; uninstanced on current base mesh.</p>' +
        '</div>';

      morphTab.insertBefore(panel, morphTab.firstChild);

      FEATURED_CANONICAL_SLIDERS.forEach(function (s) {
        var safeId = s.id.replace(/\./g, '-');
        var rng = document.getElementById('rng-core-' + safeId);
        var valEl = document.getElementById('val-core-' + safeId);
        if (rng) {
          rng.addEventListener('input', function (e) {
            var v = parseFloat(e.target.value);
            ctx.state.coreSliders = ctx.state.coreSliders || {};
            ctx.state.coreSliders[s.id] = v;
            if (valEl) valEl.textContent = v.toFixed(2);
            applyLiveSliders();
          });
        }
      });

      var contactChk = document.getElementById('chk-belly-contact');
      if (contactChk) {
        contactChk.addEventListener('change', function (e) {
          ctx.state.bellyContactVariant = !!e.target.checked;
          applyLiveSliders();
        });
      }
    }

    // 2b. Inject Anatomy Underlayers (X-Ray) Toggle Panel
    if (!document.getElementById('af-underlayers-panel')) {
      var ulPanel = document.createElement('div');
      ulPanel.id = 'af-underlayers-panel';
      ulPanel.className = 'bg-slate-900/90 border border-cyan-500/40 rounded-lg p-2.5 space-y-1.5';
      ulPanel.innerHTML =
        '<div class="flex items-center justify-between gap-2">' +
          '<h3 class="text-xs font-bold uppercase tracking-wider text-cyan-300">Anatomy Underlayers</h3>' +
          '<span class="text-[9px] font-mono-code px-1.5 py-0.5 rounded bg-cyan-500/15 text-cyan-300 border border-cyan-500/30">Skull • Jaw • Muscles</span>' +
        '</div>' +
        '<label class="flex items-center justify-between gap-2 text-xs text-slate-200 cursor-pointer bg-slate-950/90 px-2 py-1.5 rounded border border-slate-800">' +
          '<span>🦴 Anatomy Underlayers (X-Ray)</span>' +
          '<input type="checkbox" id="chk-anatomy-underlayers" class="rounded text-cyan-400 focus:ring-0" />' +
        '</label>' +
        '<p class="text-[10px] text-slate-400">Makes <span class="font-mono-code text-cyan-300">TissueHead</span> translucent, hides head fur shells, and reveals <span class="font-mono-code text-amber-300">Skull</span>, <span class="font-mono-code text-amber-300">SkullMandible</span> &amp; <span class="font-mono-code text-rose-300">Muscles</span>.</p>';

      var couplingsPanel = document.getElementById('af-canonical-couplings-panel');
      if (couplingsPanel && couplingsPanel.nextSibling) {
        morphTab.insertBefore(ulPanel, couplingsPanel.nextSibling);
      } else {
        morphTab.insertBefore(ulPanel, morphTab.firstChild);
      }

      var chkUl = document.getElementById('chk-anatomy-underlayers');
      if (chkUl) {
        chkUl.checked = !!ctx.state.showAnatomyUnderlayers;
        chkUl.addEventListener('change', function (e) {
          setAnatomyUnderlayersVisible(!!e.target.checked);
        });
      }
    }

    // 3. Inject Explicit 18+ Adult Content Gate in the Pelvic / SoS card (only if studio HTML does not already provide #chk-adult-content)
    var selPelvis = document.getElementById('sel-pelvis-addon');
    if (selPelvis && !document.getElementById('af-adult-gate-banner') && !document.getElementById('chk-adult-content')) {
      var pelvisCard = selPelvis.closest('.rounded-lg') || selPelvis.parentElement;
      var gateDiv = document.createElement('div');
      gateDiv.id = 'af-adult-gate-banner';
      gateDiv.className = 'p-2 rounded bg-rose-500/15 border border-rose-500/40 space-y-1';
      gateDiv.innerHTML =
        '<label class="flex items-center justify-between gap-2 text-xs font-medium text-rose-300 cursor-pointer">' +
          '<span>🔞 Enable 18+ Adult Anatomy (<code class="font-mono-code text-[10px]">adult_content_enabled</code>)</span>' +
          '<input type="checkbox" id="chk-adult-content" class="rounded text-amber-500 focus:ring-0" />' +
        '</label>' +
        '<p class="text-[10px] text-slate-400">Adult <code class="font-mono-code">pelvis.genital</code> modules are locked by default in both Studio and Core exports unless explicitly enabled.</p>';
      pelvisCard.insertBefore(gateDiv, pelvisCard.children[1] || pelvisCard.firstChild);

      var chkAdult = document.getElementById('chk-adult-content');
      chkAdult.addEventListener('change', function (e) {
        ctx.state.adultContentEnabled = !!e.target.checked;
        var hadAdult = isPartAdultOnly(ctx.state.equipped.pelvis);
        syncAdultGateUI();
        if (!ctx.state.adultContentEnabled && hadAdult) {
          syncAvatarSlots(['pelvis']);
          if (typeof ctx.renderSocketDropzones === 'function') ctx.renderSocketDropzones();
          if (typeof ctx.showToast === 'function') {
            ctx.showToast('🔒 Adult anatomy disabled — reverted pelvic slot to SFW Smooth');
          }
        }
      });
    }

    // 4. Viewport Scaffolding & Pack Status Pill in top HUD
    var stage = document.getElementById('af-stage') || (document.getElementById('renderCanvas') && document.getElementById('renderCanvas').closest('main'));
    if (stage && !document.getElementById('af-scaffolding-banner')) {
      var banner = document.createElement('div');
      banner.id = 'af-scaffolding-banner';
      banner.className = 'hidden absolute right-3 glass-panel px-3 py-1.5 rounded-lg border border-amber-400/50 z-10 pointer-events-none text-[11px] text-amber-200 shadow-lg';
      banner.style.bottom = '7.5rem';
      stage.appendChild(banner);
    }
  }

  function syncCanonicalControlsFromState() {
    if (!ctx || typeof document === 'undefined') return;
    var core = ctx.state.coreSliders || {};
    FEATURED_CANONICAL_SLIDERS.forEach(function (s) {
      var safeId = s.id.replace(/\./g, '-');
      var rng = document.getElementById('rng-core-' + safeId);
      var valEl = document.getElementById('val-core-' + safeId);
      var v = typeof core[s.id] === 'number' ? core[s.id] : 0;
      if (rng) rng.value = v;
      if (valEl) valEl.textContent = Number(v).toFixed(2);
    });
    var contactChk = document.getElementById('chk-belly-contact');
    if (contactChk) contactChk.checked = !!ctx.state.bellyContactVariant;
    var ulChk = document.getElementById('chk-anatomy-underlayers');
    if (ulChk) ulChk.checked = !!ctx.state.showAnatomyUnderlayers;
    syncAdultGateUI();
  }

  function linearizeCoatColorsInPlace(cols, material) {
    if (!cols) return null;
    if (window.AFPBRStudio && typeof window.AFPBRStudio.linearizeColorBuffer === 'function') {
      return window.AFPBRStudio.linearizeColorBuffer(cols, material, { targetBuffer: cols });
    }
    return cols;
  }

  var CONSTANT_COLOR_ROLES = {
    underlayer: true,
    sclera: true,
    teeth: true,
    nose: true,
    pads: true,
    eyelid: true,
    tongue: true,
    pupil: true
  };

  function invalidateCoatBlendWeights(mesh) {
    if (!mesh || !mesh.metadata) return;
    mesh.metadata.coatBlendWeights = null;
    mesh.metadata.coatBlendWeightsMeta = null;
  }

  function writeMeshColors(mesh, colors) {
    var BABYLON = window.BABYLON;
    var hasBuf = typeof mesh.isVerticesDataPresent === 'function'
      ? mesh.isVerticesDataPresent(BABYLON.VertexBuffer.ColorKind)
      : !!mesh.getVerticesData(BABYLON.VertexBuffer.ColorKind);
    if (hasBuf && typeof mesh.updateVerticesData === 'function') {
      mesh.updateVerticesData(BABYLON.VertexBuffer.ColorKind, colors, true);
    } else {
      mesh.setVerticesData(BABYLON.VertexBuffer.ColorKind, colors, true);
    }
    mesh.hasVertexAlpha = false;
  }

  function normalizeDirtyColorSet(dirtyColors) {
    if (dirtyColors === undefined || dirtyColors === null) return null;
    var set = new Set();
    if (typeof dirtyColors === 'string') {
      if (dirtyColors) set.add(dirtyColors);
    } else if (dirtyColors instanceof Set) {
      dirtyColors.forEach(function (k) { if (k) set.add(k); });
    } else if (Array.isArray(dirtyColors)) {
      for (var i = 0; i < dirtyColors.length; i++) {
        if (dirtyColors[i]) set.add(dirtyColors[i]);
      }
    } else {
      return null;
    }
    return set.size > 0 ? set : null;
  }

  function isRoleAffectedByColors(colorRole, dirtySet, activeSpecies) {
    if (CONSTANT_COLOR_ROLES[colorRole]) return false;
    if (!dirtySet) return true;
    if (colorRole === 'iris') return dirtySet.has('glow');
    if (colorRole === 'claws') return dirtySet.has('claws');
    if (colorRole === 'head' || colorRole === 'ear_inner' || colorRole === 'tuft_secondary') {
      return dirtySet.has('primary') || dirtySet.has('secondary');
    }
    if (colorRole === 'ear_outer' || colorRole === 'limb_lower') {
      return dirtySet.has('primary') || dirtySet.has('accent');
    }
    if (colorRole === 'tail') {
      if (activeSpecies === 'fennec' || activeSpecies === 'wolf') {
        return dirtySet.has('primary') || dirtySet.has('secondary');
      }
      return dirtySet.has('primary') || dirtySet.has('secondary') || dirtySet.has('accent');
    }
    if (colorRole === 'body') {
      return dirtySet.has('primary') || dirtySet.has('secondary') || dirtySet.has('accent');
    }
    return dirtySet.has('primary');
  }

  function parseLiveColorsPalette() {
    var BABYLON = window.BABYLON;
    var colors = (ctx && ctx.state && ctx.state.colors) || {};
    return {
      primary: BABYLON.Color3.FromHexString(colors.primary || '#e09f5a'),
      secondary: BABYLON.Color3.FromHexString(colors.secondary || '#fff3e0'),
      accent: BABYLON.Color3.FromHexString(colors.accent || '#3b2314'),
      glow: BABYLON.Color3.FromHexString(colors.glow || '#06b6d4'),
      claws: BABYLON.Color3.FromHexString(colors.claws || '#d4af37')
    };
  }

  function fillUniformColor(cols, count, r, g, b) {
    for (var i = 0; i < count; i++) {
      var o = i * 4;
      cols[o] = r;
      cols[o + 1] = g;
      cols[o + 2] = b;
      cols[o + 3] = 1.0;
    }
    return cols;
  }

  function ensureCoatBlendWeights(mesh, colorRole, count, activeSpecies, existingPositions) {
    var BABYLON = window.BABYLON;
    var meta = mesh.metadata || (mesh.metadata = {});
    var weights = meta.coatBlendWeights;
    var wMeta = meta.coatBlendWeightsMeta;
    if (
      weights &&
      weights instanceof Float32Array &&
      weights.length === count * 2 &&
      wMeta &&
      wMeta.colorRole === colorRole &&
      wMeta.vertexCount === count &&
      (colorRole !== 'tail' || wMeta.activeSpecies === activeSpecies)
    ) {
      return weights;
    }

    var positions = existingPositions || mesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
    if (!positions || positions.length < count * 3) return null;

    if (!weights || !(weights instanceof Float32Array) || weights.length !== count * 2) {
      weights = new Float32Array(count * 2);
    }

    var isLightTailTip = (activeSpecies === 'fennec' || activeSpecies === 'wolf');
    for (var v = 0; v < count; v++) {
      var px = positions[v * 3];
      var py = positions[v * 3 + 1];
      var pz = positions[v * 3 + 2];
      var wS = 0;
      var wA = 0;

      if (colorRole === 'body') {
        // Ventral chest/belly countershading + lower forearm/ankle sock accents
        var ventral = clamp((pz - 0.03) * 6.5, 0, 1) * clamp(1 - Math.abs(px) / 0.145, 0, 1) * clamp((py - 0.78) * 3.0, 0, 1);
        var tS = ventral * 0.78;
        var wristSock = clamp((Math.abs(px) - 0.34) / 0.16, 0, 1);
        var ankleSock = clamp((0.28 - py) / 0.24, 0, 1);
        var tA = Math.max(wristSock, ankleSock) * 0.65;
        wS = tS * (1 - tA);
        wA = tA;
      } else if (colorRole === 'head') {
        // Muzzle bridge/underside & cheek countershading
        var muzzleShade = clamp((pz - 0.055) * 7.5, 0, 1) * clamp((1.505 - py) * 10.0, 0, 1);
        var throatShade = clamp((pz - 0.015) * 6.0, 0, 1) * clamp((1.455 - py) * 12.0, 0, 1);
        wS = Math.max(muzzleShade * 0.75, throatShade * 0.78);
      } else if (colorRole === 'ear_outer') {
        var earTip = clamp((py - 1.59) / 0.07, 0, 1);
        wA = earTip * 0.82;
      } else if (colorRole === 'tail') {
        var distBack = clamp((-pz - 0.12) / 0.38, 0, 1);
        var under = clamp((0.88 - py) * 4.0, 0, 1) * 0.55;
        var tailTip = clamp((distBack - 0.62) / 0.38, 0, 1);
        var tTip = tailTip * 0.88;
        if (isLightTailTip) {
          wS = under * (1 - tTip) + tTip;
        } else {
          wS = under * (1 - tTip);
          wA = tTip;
        }
      } else if (colorRole === 'limb_lower') {
        var pawSock = clamp((0.35 - py) / 0.30, 0, 1);
        wA = pawSock * 0.68;
      }

      weights[v * 2] = wS;
      weights[v * 2 + 1] = wA;
    }
    meta.coatBlendWeights = weights;
    meta.coatBlendWeightsMeta = {
      colorRole: colorRole,
      vertexCount: count,
      activeSpecies: activeSpecies
    };
    return weights;
  }

  function computeMeshCoatColors(mesh, colorRole, parsedPalette) {
    var BABYLON = window.BABYLON;
    var meta = mesh.metadata || (mesh.metadata = {});
    var targetMat = meta.defaultMaterial || mesh.material;
    var count = (typeof mesh.getTotalVertices === 'function') ? mesh.getTotalVertices() : 0;
    var positions = null;
    if (!count) {
      positions = mesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
      if (!positions) return null;
      count = (positions.length / 3) | 0;
    }
    if (count <= 0) return null;

    var cols = meta.coatColors;
    if (!cols || !(cols instanceof Float32Array) || cols.length !== count * 4) {
      cols = new Float32Array(count * 4);
      meta.coatColors = cols;
    }

    if (colorRole === 'underlayer') {
      var isMuscle = String(mesh.name || '').toLowerCase().indexOf('muscle') >= 0;
      fillUniformColor(
        cols, count,
        isMuscle ? 0.76 : 0.91,
        isMuscle ? 0.24 : 0.87,
        isMuscle ? 0.26 : 0.78
      );
      return linearizeCoatColorsInPlace(cols, targetMat);
    }
    if (colorRole === 'teeth' || colorRole === 'nose' || colorRole === 'pads' || colorRole === 'eyelid') {
      // Dedicated AFPBRStudio PBR materials (teeth, noseLeather, eyelid) supply calibrated albedo
      return fillUniformColor(cols, count, 1, 1, 1);
    }
    if (colorRole === 'sclera') {
      fillUniformColor(cols, count, 0.95, 0.96, 0.98);
      return linearizeCoatColorsInPlace(cols, targetMat);
    }
    if (colorRole === 'tongue') {
      fillUniformColor(cols, count, 0.78, 0.34, 0.38);
      return linearizeCoatColorsInPlace(cols, targetMat);
    }
    if (colorRole === 'pupil') {
      fillUniformColor(cols, count, 0.05, 0.05, 0.07);
      return linearizeCoatColorsInPlace(cols, targetMat);
    }

    var palette = (parsedPalette && parsedPalette.primary) ? parsedPalette : parseLiveColorsPalette();
    var cPrimary = palette.primary;
    var cSecondary = palette.secondary;
    var cAccent = palette.accent;
    var cGlow = palette.glow;
    var cClaws = palette.claws;

    if (colorRole === 'iris') {
      fillUniformColor(cols, count, cGlow.r, cGlow.g, cGlow.b);
      return linearizeCoatColorsInPlace(cols, targetMat);
    }
    if (colorRole === 'claws') {
      fillUniformColor(cols, count, cClaws.r, cClaws.g, cClaws.b);
      return linearizeCoatColorsInPlace(cols, targetMat);
    }
    if (colorRole === 'tuft_secondary') {
      fillUniformColor(
        cols, count,
        cPrimary.r + (cSecondary.r - cPrimary.r) * 0.72,
        cPrimary.g + (cSecondary.g - cPrimary.g) * 0.72,
        cPrimary.b + (cSecondary.b - cPrimary.b) * 0.72
      );
      return linearizeCoatColorsInPlace(cols, targetMat);
    }
    if (colorRole === 'ear_inner') {
      fillUniformColor(
        cols, count,
        cPrimary.r + (cSecondary.r - cPrimary.r) * 0.80,
        cPrimary.g + (cSecondary.g - cPrimary.g) * 0.80,
        cPrimary.b + (cSecondary.b - cPrimary.b) * 0.80
      );
      return linearizeCoatColorsInPlace(cols, targetMat);
    }

    // Organic coat countershading (body, head, ear_outer, tail, limb_lower) via cached coatBlendWeights
    if (
      colorRole === 'body' ||
      colorRole === 'head' ||
      colorRole === 'ear_outer' ||
      colorRole === 'tail' ||
      colorRole === 'limb_lower'
    ) {
      var activeSpecies = ctx && ctx.state ? ctx.state.activeSpecies : null;
      var weights = ensureCoatBlendWeights(mesh, colorRole, count, activeSpecies, positions);
      if (!weights) return null;
      var pR = cPrimary.r, pG = cPrimary.g, pB = cPrimary.b;
      var sR = cSecondary.r, sG = cSecondary.g, sB = cSecondary.b;
      var aR = cAccent.r, aG = cAccent.g, aB = cAccent.b;
      for (var v = 0; v < count; v++) {
        var wS = weights[v * 2];
        var wA = weights[v * 2 + 1];
        var wP = 1 - wS - wA;
        var o = v * 4;
        cols[o] = pR * wP + sR * wS + aR * wA;
        cols[o + 1] = pG * wP + sG * wS + aG * wA;
        cols[o + 2] = pB * wP + sB * wS + aB * wA;
        cols[o + 3] = 1.0;
      }
      return linearizeCoatColorsInPlace(cols, targetMat);
    }

    fillUniformColor(cols, count, cPrimary.r, cPrimary.g, cPrimary.b);
    return linearizeCoatColorsInPlace(cols, targetMat);
  }

  function classifySubmeshAppearance(meshName, packCategory) {
    var lower = String(meshName || '').toLowerCase();
    var mats = ctx.materials;
    if (packCategory === 'body') {
      return { role: 'body', mat: mats.organicSkin, isFurred: true, furEligible: true };
    }
    if (packCategory === 'head') {
      if (lower.indexOf('skull') >= 0 || lower.indexOf('muscle') >= 0) {
        return { role: 'underlayer', mat: mats.organicSkin, isFurred: false, furEligible: false, underlayer: true };
      }
      if (lower.indexOf('eyeball') >= 0) return { role: 'sclera', mat: mats.eyeSclera || mats.eyeIris, isFurred: false, furEligible: false };
      if (lower.indexOf('teeth') >= 0) return { role: 'teeth', mat: mats.teeth || mats.organicSkin, isFurred: false, furEligible: false };
      if (lower.indexOf('iris') >= 0) return { role: 'iris', mat: mats.eyeIris, isFurred: false, furEligible: false };
      if (lower.indexOf('pupil') >= 0) return { role: 'pupil', mat: mats.eyeSclera || mats.eyelid, isFurred: false, furEligible: false };
      if (lower.indexOf('throat') >= 0 || lower.indexOf('tongue') >= 0) return { role: 'tongue', mat: mats.tongueMouth || mats.eyelid, isFurred: false, furEligible: false };
      if (lower.indexOf('noseleather') >= 0) return { role: 'nose', mat: mats.noseLeather || mats.organicSkin, isFurred: false, furEligible: false };
      if (lower.indexOf('lidmargin') >= 0 || lower.indexOf('eyelid') >= 0) {
        return { role: 'eyelid', mat: mats.eyelid || mats.organicSkin, isFurred: false, furEligible: false };
      }
      if (lower.indexOf('ear_l') >= 0 || lower.indexOf('ear_r') >= 0) {
        return { role: 'ear_outer', mat: mats.organicSkin, isFurred: true, furEligible: true };
      }
      return { role: 'head', mat: mats.organicSkin, isFurred: true, furEligible: true };
    }
    if (packCategory === 'horns') {
      return { role: 'claws', mat: mats.claws, isFurred: false, furEligible: false };
    }
    if (packCategory === 'ears') {
      if (lower.indexOf('primitive1') >= 0 || lower.indexOf('inner') >= 0) {
        return { role: 'ear_inner', mat: mats.organicSkin, isFurred: false, furEligible: false };
      }
      return { role: 'ear_outer', mat: mats.organicSkin, isFurred: true, furEligible: true };
    }
    if (packCategory === 'tufts') {
      return { role: 'tuft_secondary', mat: mats.organicSkin, isFurred: true, furEligible: true };
    }
    if (packCategory === 'tail') {
      if (lower.indexOf('tip') >= 0 || lower.indexOf('primitive1') >= 0) {
        return { role: 'tuft_secondary', mat: mats.organicSkin, isFurred: true, furEligible: true };
      }
      return { role: 'tail', mat: mats.organicSkin, isFurred: true, furEligible: true };
    }
    if (lower.indexOf('claws') >= 0) {
      return { role: 'claws', mat: mats.claws, isFurred: false, furEligible: false };
    }
    if (lower.indexOf('pads') >= 0) {
      return { role: 'pads', mat: mats.noseLeather || mats.organicSkin, isFurred: false, furEligible: false };
    }
    return { role: 'limb_lower', mat: mats.organicSkin, isFurred: true, furEligible: true };
  }

  function getTissueHeadXrayMaterial() {
    if (!ctx || !ctx.scene || typeof window === 'undefined' || !window.BABYLON) return null;
    var BABYLON = window.BABYLON;
    if (ctx.scene.__afTissueXrayMat && !ctx.scene.__afTissueXrayMat.isDisposed) {
      var existing = ctx.scene.__afTissueXrayMat;
      existing.wireframe = !!(ctx.state && ctx.state.wireframe);
      return existing;
    }
    var mat = new BABYLON.PBRMaterial('matTissueHeadXray', ctx.scene);
    mat.albedoColor = new BABYLON.Color3(1, 1, 1);
    mat.metallic = 0.0;
    mat.roughness = 0.55;
    mat.alpha = 0.30;
    mat.transparencyMode = BABYLON.PBRMaterial.PBRMATERIAL_ALPHABLEND;
    mat.needDepthPrePass = true;
    mat.backFaceCulling = false;
    mat.twoSidedLighting = true;
    mat.wireframe = !!(ctx.state && ctx.state.wireframe);
    ctx.scene.__afTissueXrayMat = mat;
    return mat;
  }

  function applyUnderlayerVisibility() {
    if (!ctx) return;
    var show = !!(ctx.state && ctx.state.showAnatomyUnderlayers);
    var hasExternalHidden = !!(ctx.state && Array.isArray(ctx.state.importedGlbMeshes) &&
      ctx.state.importedGlbMeshes.length > 0 && !ctx.state.externalOverlayMode);
    var meshes = ctx.getAvatarMeshes();
    meshes.forEach(function (m) {
      if (!m || (typeof m.isDisposed === 'function' && m.isDisposed())) return;
      var meta = m.metadata || {};
      if (meta.underlayer) {
        m.isVisible = show && !hasExternalHidden;
        m.isPickable = false;
      } else if (meta.packCategory === 'head' && String(m.name || '').indexOf('TissueHead') >= 0) {
        if (!ctx.state.showWeightHeatmap) {
          if (show) {
            var xrayMat = getTissueHeadXrayMaterial();
            if (xrayMat) m.material = xrayMat;
          } else if (meta.defaultMaterial) {
            m.material = meta.defaultMaterial;
          }
        }
      }
    });
    var chkUl = document.getElementById('chk-anatomy-underlayers');
    if (chkUl) chkUl.checked = show;
  }

  function setAnatomyUnderlayersVisible(visible) {
    if (!ctx) return;
    ctx.state.showAnatomyUnderlayers = !!visible;
    applyUnderlayerVisibility();
    if (ctx.shadowRig && typeof ctx.shadowRig.syncAvatarMeshes === 'function') {
      ctx.shadowRig.syncAvatarMeshes(ctx.getAvatarMeshes());
    }
    if (typeof ctx.rebuildShellFur === 'function') {
      ctx.rebuildShellFur();
    }
  }

  function applyBodySlotTriangleMask(bodyMesh, maskOpts) {
    var posKind = (typeof window !== 'undefined' && window.BABYLON && window.BABYLON.VertexBuffer && window.BABYLON.VertexBuffer.PositionKind) || 'position';
    if (!bodyMesh.metadata) bodyMesh.metadata = {};
    if (!bodyMesh.metadata.originalIndices) {
      var orig = bodyMesh.getIndices();
      if (!orig) return;
      bodyMesh.metadata.originalIndices = Array.from(orig);
    }
    var srcIndices = bodyMesh.metadata.originalIndices;
    var positions = bodyMesh.getVerticesData(posKind);
    if (!positions) return;

    var needMask = maskOpts.hideLegL || maskOpts.hideLegR ||
                   maskOpts.hideFootL || maskOpts.hideFootR ||
                   maskOpts.hideHandL || maskOpts.hideHandR ||
                   maskOpts.hideArmL || maskOpts.hideArmR;
    if (!needMask) {
      bodyMesh.setIndices(srcIndices);
      return;
    }

    var filtered = [];
    for (var i = 0; i < srcIndices.length; i += 3) {
      var a = srcIndices[i], b = srcIndices[i + 1], c = srcIndices[i + 2];
      var cx = (positions[a * 3] + positions[b * 3] + positions[c * 3]) / 3;
      var cy = (positions[a * 3 + 1] + positions[b * 3 + 1] + positions[c * 3 + 1]) / 3;

      var drop = false;
      if (maskOpts.hideLegL && cx > 0.035 && cy <= 0.898) drop = true;
      if (maskOpts.hideLegR && cx < -0.035 && cy <= 0.898) drop = true;
      if (maskOpts.hideFootL && cx > 0.035 && cy <= 0.266) drop = true;
      if (maskOpts.hideFootR && cx < -0.035 && cy <= 0.266) drop = true;
      if (maskOpts.hideHandL && cx > 0.435 && cy > 0.85 && cy < 1.15) drop = true;
      if (maskOpts.hideHandR && cx < -0.435 && cy > 0.85 && cy < 1.15) drop = true;
      if (maskOpts.hideArmL && cx > 0.185 && cy > 0.92) drop = true;
      if (maskOpts.hideArmR && cx < -0.185 && cy > 0.92) drop = true;

      if (!drop) {
        filtered.push(a, b, c);
      }
    }
    bodyMesh.setIndices(filtered);
  }

  async function importPackMeshes(relPath, packCategory, filterFn, isStaleFn) {
    var BABYLON = window.BABYLON;
    var checkStale = typeof isStaleFn === 'function' ? isStaleFn : function () { return false; };
    if (ctx && typeof ctx.ensureBabylonPlugin === 'function') {
      await ctx.ensureBabylonPlugin('loaders');
    } else if (typeof window.ensureBabylonPlugin === 'function') {
      await window.ensureBabylonPlugin('loaders');
    }
    var ab = await fetchGlbBuffer(relPath);
    if (checkStale()) return [];

    var blob = new Blob([ab], { type: 'model/gltf-binary' });
    var blobUrl = URL.createObjectURL(blob);
    var result;
    try {
      result = await BABYLON.SceneLoader.ImportMeshAsync('', '', blobUrl, ctx.scene, null, '.glb');
    } finally {
      URL.revokeObjectURL(blobUrl);
    }

    if (checkStale()) {
      result.meshes.forEach(function (m) { m.dispose(); });
      result.skeletons.forEach(function (s) { s.dispose(); });
      result.transformNodes.forEach(function (t) { t.dispose(); });
      return [];
    }

    var kept = [];
    result.meshes.forEach(function (m) {
      if (!m.getTotalVertices || m.getTotalVertices() === 0) {
        return;
      }
      if (filterFn && !filterFn(m)) {
        m.dispose();
        return;
      }

      // Unparent from __root__ / imported rig nodes: raw GLB coordinates (+X left,
      // +Y up, +Z forward) match canonical rigNodes & avatarSkeleton 1:1.
      m.parent = null;
      m.position.set(0, 0, 0);
      m.rotationQuaternion = null;
      m.rotation.set(0, 0, 0);
      m.scaling.set(1, 1, 1);
      m.overrideMaterialSideOrientation = BABYLON.Material.CounterClockWiseSideOrientation;

      var appearance = classifySubmeshAppearance(m.name, packCategory);
      m.material = appearance.mat;

      // Preserve exact authored 36-bone weights for heatmap inspection & glTF export
      var mIndices = m.getVerticesData(BABYLON.VertexBuffer.MatricesIndicesKind);
      var mWeights = m.getVerticesData(BABYLON.VertexBuffer.MatricesWeightsKind);

      if (ctx.avatarSkeleton) {
        m.skeleton = ctx.avatarSkeleton;
        m.numBoneInfluencers = 4;
      }

      var isSculptableHeadMesh = (packCategory === 'head' && /^head_v5__(TissueHead|Jaw|NoseLeather)$/i.test(m.name));
      var isBodyMesh = (packCategory === 'body');
      var restPositions = null;
      var restNormals = null;
      var originalIndices = null;
      var morphTargetDeltas = null;
      var bodyEdges = null;
      var composedPositions = null;
      var composedNormals = null;
      var composerScratch = null;

      var isTissueHead = (packCategory === 'head' && m.name.indexOf('TissueHead') >= 0);
      var weldedTissueHead = false;
      if (isTissueHead && window.AFSculpt && typeof window.AFSculpt.weldMeshVertices === 'function') {
        window.AFSculpt.weldMeshVertices(BABYLON, m, 1e-5);
        mIndices = m.getVerticesData(BABYLON.VertexBuffer.MatricesIndicesKind);
        mWeights = m.getVerticesData(BABYLON.VertexBuffer.MatricesWeightsKind);
        weldedTissueHead = !!(m.metadata && m.metadata.weldedPrimitive);
      }

      if (isSculptableHeadMesh || isBodyMesh) {
        var pos = m.getVerticesData(BABYLON.VertexBuffer.PositionKind);
        var nrm = m.getVerticesData(BABYLON.VertexBuffer.NormalKind);
        if (pos) m.setVerticesData(BABYLON.VertexBuffer.PositionKind, pos.slice(), true);
        if (nrm) m.setVerticesData(BABYLON.VertexBuffer.NormalKind, nrm.slice(), true);

        if (isBodyMesh && pos) {
          restPositions = new Float32Array(pos);
          restNormals = nrm ? new Float32Array(nrm) : new Float32Array(pos.length);
          var rawIdx = m.getIndices();
          originalIndices = rawIdx ? Array.from(rawIdx) : null;
          morphTargetDeltas = Object.create(null);

          var bodyMtm = m.morphTargetManager;
          if (bodyMtm && bodyMtm.numTargets > 0) {
            for (var ti = 0; ti < bodyMtm.numTargets; ti++) {
              var mt = bodyMtm.getTarget(ti);
              if (!mt || !mt.name) continue;
              var tPos = mt.getPositions();
              if (tPos && tPos.length === restPositions.length) {
                // Babylon's glTF loader stores absolute target positions (rest + delta)
                var delta = new Float32Array(restPositions.length);
                for (var vi = 0; vi < restPositions.length; vi++) {
                  delta[vi] = tPos[vi] - restPositions[vi];
                }
                morphTargetDeltas[mt.name] = delta;
              }
            }
          }

          var composer = getBodyComposer();
          var vCount = (restPositions.length / 3) | 0;
          if (composer && originalIndices) {
            bodyEdges = composer.buildUniqueEdges(originalIndices, vCount, restPositions);
          }
          composedPositions = new Float32Array(restPositions.length);
          composedNormals = new Float32Array(restPositions.length);
          if (composer) {
            composerScratch = composer.createScratchBuffers(vCount);
          }
        }
      }

      var headBoneName = (packCategory === 'head')
        ? ((m.name.indexOf('Jaw') >= 0 || m.name.indexOf('TeethLower') >= 0 || m.name.indexOf('Tongue') >= 0) ? 'Jaw' : 'Head')
        : null;

      m.metadata = {
        authoredPack: true,
        assetSource: 'authored_glb',
        packPath: relPath,
        packCategory: packCategory,
        boneName: headBoneName,
        colorRole: appearance.role,
        defaultMaterial: appearance.mat,
        isFurred: !!appearance.isFurred,
        furEligible: !!appearance.furEligible,
        underlayer: !!appearance.underlayer,
        matricesIndices: mIndices ? new Float32Array(mIndices) : null,
        matricesWeights: mWeights ? new Float32Array(mWeights) : null,
        sculptable: isSculptableHeadMesh,
        originalIndices: originalIndices,
        restPositions: restPositions,
        restNormals: restNormals,
        morphTargetDeltas: morphTargetDeltas,
        bodyEdges: bodyEdges,
        composedPositions: composedPositions,
        composedNormals: composedNormals,
        composerScratch: composerScratch,
        substrates: null,
        cpuComposed: false,
        weldedPrimitive: weldedTissueHead
      };
      if (appearance.underlayer) {
        m.isVisible = !!(ctx.state && ctx.state.showAnatomyUnderlayers);
        m.isPickable = false;
      }

      var coatColors = computeMeshCoatColors(m, appearance.role);
      if (coatColors) {
        m.setVerticesData(BABYLON.VertexBuffer.ColorKind, coatColors, true);
        m.hasVertexAlpha = false;
        m.metadata.coatColors = coatColors;
      }

      // Ensure non-degenerate UVs exist for PBR bumpTexture & anisotropy tangent basis
      if (!m.isVerticesDataPresent(BABYLON.VertexBuffer.UVKind)) {
        var posUv = m.getVerticesData(BABYLON.VertexBuffer.PositionKind);
        if (posUv && posUv.length >= 3) {
          var vCount = posUv.length / 3;
          var uvs = new Float32Array(vCount * 2);
          for (var ui = 0; ui < vCount; ui++) {
            var ux = posUv[ui * 3];
            var uy = posUv[ui * 3 + 1];
            var uz = posUv[ui * 3 + 2];
            uvs[ui * 2] = Math.atan2(ux, uz) / (Math.PI * 2) + 0.5;
            uvs[ui * 2 + 1] = uy;
          }
          m.setVerticesData(BABYLON.VertexBuffer.UVKind, uvs, false);
        }
      }

      if (packCategory === 'head' && ctx.sculptController && typeof ctx.sculptController.registerPartOnAttach === 'function') {
        var preBakeInfo = null;
        if (/^head_v5__(Eyeball|Iris)_[LR]$/i.test(m.name)) {
          var eyePos = m.getVerticesData(BABYLON.VertexBuffer.PositionKind);
          if (eyePos && eyePos.length >= 3) {
            var minX = Infinity, minY = Infinity, minZ = Infinity;
            var maxX = -Infinity, maxY = -Infinity, maxZ = -Infinity;
            for (var ei = 0; ei < eyePos.length; ei += 3) {
              var ex = eyePos[ei], ey = eyePos[ei + 1], ez = eyePos[ei + 2];
              if (ex < minX) minX = ex; if (ex > maxX) maxX = ex;
              if (ey < minY) minY = ey; if (ey > maxY) maxY = ey;
              if (ez < minZ) minZ = ez; if (ez > maxZ) maxZ = ez;
            }
            preBakeInfo = {
              worldCenter: new BABYLON.Vector3(0.5 * (minX + maxX), 0.5 * (minY + maxY), 0.5 * (minZ + maxZ)),
              rx: Math.max(1e-4, 0.5 * (maxX - minX)),
              ry: Math.max(1e-4, 0.5 * (maxY - minY)),
              rz: Math.max(1e-4, 0.5 * (maxZ - minZ)),
              rotY: 0
            };
          }
        }
        ctx.sculptController.registerPartOnAttach(m, headBoneName, preBakeInfo);
      }

      kept.push(m);
    });

    // Dispose imported duplicate skeletons, transform nodes, and empty __root__
    result.skeletons.forEach(function (s) { s.dispose(); });
    result.transformNodes.forEach(function (t) { t.dispose(); });
    result.meshes.forEach(function (m) {
      if (!m.isDisposed() && (!m.getTotalVertices || m.getTotalVertices() === 0)) {
        m.dispose();
      }
    });

    return kept;
  }

  function buildRawCanonicalSliderVector() {
    var raw = {};
    var state = ctx.state;
    var core = state.coreSliders || {};
    Object.keys(core).forEach(function (k) {
      if (typeof core[k] === 'number' && Number.isFinite(core[k])) {
        raw[k] = core[k];
      }
    });

    // Base body profile baselines on makehuman_hm08 when Bara is selected
    if (state.baseBody === 'bara') {
      if (raw['body.build.bara_strongman'] === undefined) raw['body.build.bara_strongman'] = 0.65;
      if (raw['body.build.chest_width'] === undefined) raw['body.build.chest_width'] = 0.45;
    } else if (state.baseBody === 'maxine') {
      if (raw['body.tissue.overall'] === undefined) raw['body.tissue.overall'] = 0.25;
    }

    // BodySlide UI sliders → canonical vocabulary IDs
    var bsd = state.bodyslide || {};
    if (typeof bsd.samson === 'number' && (bsd.samson !== 0 || raw['body.build.muscle'] === undefined)) {
      raw['body.build.muscle'] = bsd.samson * 0.01;
    }
    if (typeof bsd.samuel === 'number' && (bsd.samuel !== 0 || raw['body.belly.protrusion'] === undefined)) {
      raw['body.belly.protrusion'] = bsd.samuel * 0.01;
    }
    if (typeof bsd.samael === 'number' && (bsd.samael !== 0 || raw['body.himbo.lean'] === undefined)) {
      raw['body.himbo.lean'] = bsd.samael * 0.01;
    }
    if (typeof bsd.glutes === 'number' && raw['body.himbo.legs_glutes'] === undefined) {
      raw['body.himbo.legs_glutes'] = bsd.glutes * 0.01;
    }
    if (typeof bsd.traps === 'number' && raw['body.himbo.arms_traps'] === undefined) {
      raw['body.himbo.arms_traps'] = bsd.traps * 0.01;
    }
    if (typeof bsd.meaner === 'number') {
      var meanerDelta = (bsd.meaner - 20) / 80;
      if (Math.abs(meanerDelta) > 1e-4 || raw['head.brow.projection'] === undefined) {
        raw['head.brow.projection'] = clamp((raw['head.brow.projection'] || 0) + meanerDelta * 0.65, -1, 1);
      }
    }

    // Proportion sliders (morph.*) → additive canonical deltas without mesh rebuilds
    var morphs = state.morphs || {};
    var torsoDelta = ((morphs.torso ?? 1.0) - 1.0) / 0.45;
    var shoulderDelta = ((morphs.shoulders ?? 1.0) - 1.0) / 0.40;
    if (Math.abs(torsoDelta) > 1e-4 || Math.abs(shoulderDelta) > 1e-4) {
      var chestVal = clamp((raw['body.build.chest_width'] || 0) + torsoDelta * 0.7 + shoulderDelta * 0.5, 0, 1.0);
      if (chestVal > 1e-4) raw['body.build.chest_width'] = chestVal;
    }
    var limbDelta = ((morphs.limbs ?? 1.0) - 1.0) / 0.45;
    if (Math.abs(limbDelta) > 1e-4) {
      var forearmVal = clamp((raw['body.forearm.mass'] || 0) + limbDelta * 0.85, 0, 1.0);
      if (forearmVal > 1e-4) raw['body.forearm.mass'] = forearmVal;
    }

    // Organic torso morph presets → additive instanced body slider offsets (clamped 0..1)
    var eq = state.equipped || {};
    var torsoPreset = TORSO_MORPH_PRESETS[eq.torso];
    if (torsoPreset) {
      Object.keys(torsoPreset).forEach(function (sid) {
        var baseVal = typeof raw[sid] === 'number' ? raw[sid] : 0;
        raw[sid] = clamp(baseVal + torsoPreset[sid], 0.0, 1.0);
      });
    }

    // Species head baseline (derived from equipped head card) + headShape / muzzle sliders → canonical head.* sliders
    var spHead = SPECIES_HEAD_MORPHS[resolveHeadSpecies(state)] || {};
    var hs = state.headShape || {};
    var muzzleLenDelta = ((morphs.muzzle ?? 1.0) - 1.0) / 0.55;
    var headMap = {
      'head.cranium.width': (spHead['head.cranium.width'] || 0) + (((hs.width ?? 1.0) - 1.0) / 0.35),
      'head.cranium.height': (spHead['head.cranium.height'] || 0) + (((hs.height ?? 1.0) - 1.0) / 0.35),
      'head.muzzle.length': (spHead['head.muzzle.length'] || 0) + muzzleLenDelta,
      'head.muzzle.width': (spHead['head.muzzle.width'] || 0) + (((hs.muzzleWidth ?? 1.0) - 1.0) / 0.35),
      'head.muzzle.depth': (spHead['head.muzzle.depth'] || 0) + (((hs.muzzleHeight ?? 1.0) - 1.0) / 0.35),
      'head.jaw.width': (spHead['head.jaw.width'] || 0) + (((hs.jawWidth ?? 1.0) - 1.0) / 0.35),
      'head.cheek.width': (spHead['head.cheek.width'] || 0) + (((hs.cheek ?? 1.0) - 1.0) / 0.35),
      'head.brow.projection': (spHead['head.brow.projection'] || 0) + (raw['head.brow.projection'] || 0) + (((hs.brow ?? 1.0) - 1.0) / 0.35)
    };
    Object.keys(headMap).forEach(function (hid) {
      raw[hid] = clamp(headMap[hid], -1.0, 1.25);
    });

    return raw;
  }

  function applyLiveSliders() {
    if (!ctx) return null;
    var bundle = getBundle();
    var couplingsMod = typeof window !== 'undefined' ? window.AFCouplings : null;
    var raw = buildRawCanonicalSliderVector();

    var evalRes;
    if (bundle && couplingsMod && typeof couplingsMod.evaluateEffectiveVector === 'function') {
      evalRes = couplingsMod.evaluateEffectiveVector(bundle.sliders, bundle.couplings, raw);
    } else {
      evalRes = { sliders: raw, derived: {}, warnings: [] };
    }
    lastCouplingEval = evalRes;
    liveSliderBuildCount++;

    var eff = evalRes.sliders || evalRes.effective || {};
    var derived = evalRes.derived || {};
    var bodySpec = resolveBodySpec(ctx.state.baseBody);
    var composer = getBodyComposer();
    var BABYLON = window.BABYLON;
    var activeBodyMesh = null;

    // 1. Update body via staged CPU composer (with GPU fallback) and head via GPU MorphTargetManager
    var meshes = ctx.getAvatarMeshes();
    meshes.forEach(function (mesh) {
      var mtm = mesh.morphTargetManager;

      if (mesh.metadata && mesh.metadata.packCategory === 'body' && bodySpec && bodySpec.morph_targets) {
        activeBodyMesh = mesh;
        var canComposeCpu = Boolean(
          composer &&
          mesh.metadata.substrates &&
          mesh.metadata.restPositions &&
          mesh.metadata.morphTargetDeltas &&
          mesh.metadata.substrates.vertexCount === ((mesh.metadata.restPositions.length / 3) | 0)
        );

        if (canComposeCpu) {
          // Zero GPU morph influences so the GPU does not double-apply morph targets
          if (mtm && mtm.numTargets > 0) {
            for (var zi = 0; zi < mtm.numTargets; zi++) {
              var zt = mtm.getTarget(zi);
              if (zt) zt.influence = 0;
            }
          }

          var compRes = composer.composeBodyPositions({
            basePositions: mesh.metadata.restPositions,
            morphDeltas: mesh.metadata.morphTargetDeltas,
            morphMeta: bodySpec.morph_targets,
            sliderGroups: getSliderGroupsMap(),
            substrates: mesh.metadata.substrates,
            effectiveSliders: eff,
            derived: derived,
            bellyVariant: ctx.state.bellyContactVariant ? 'contact' : null,
            edges: mesh.metadata.bodyEdges,
            outPositions: mesh.metadata.composedPositions,
            scratch: mesh.metadata.composerScratch
          });

          mesh.updateVerticesData(BABYLON.VertexBuffer.PositionKind, compRes.positions);
          var nrmIndices = mesh.metadata.originalIndices || mesh.getIndices();
          if (nrmIndices && mesh.metadata.composedNormals && BABYLON.VertexData && typeof BABYLON.VertexData.ComputeNormals === 'function') {
            BABYLON.VertexData.ComputeNormals(compRes.positions, nrmIndices, mesh.metadata.composedNormals, { useRightHandedSystem: true });
            mesh.updateVerticesData(BABYLON.VertexBuffer.NormalKind, mesh.metadata.composedNormals);
          }
          mesh.metadata.cpuComposed = true;
          mesh.metadata.lastAppliedSliders = compRes.applied;
        } else {
          // Clean fallback to GPU morph targets when substrate pack is absent or failed to load
          if (mesh.metadata.cpuComposed && mesh.metadata.restPositions) {
            mesh.updateVerticesData(BABYLON.VertexBuffer.PositionKind, mesh.metadata.restPositions);
            if (mesh.metadata.restNormals) {
              mesh.updateVerticesData(BABYLON.VertexBuffer.NormalKind, mesh.metadata.restNormals);
            }
            mesh.metadata.cpuComposed = false;
          }
          if (!mtm || mtm.numTargets === 0) return;

          var byNameBody = {};
          for (var bi = 0; bi < mtm.numTargets; bi++) {
            var bt = mtm.getTarget(bi);
            if (bt && bt.name) byNameBody[bt.name] = bt;
          }
          Object.keys(bodySpec.morph_targets).forEach(function (sid) {
            var spec = bodySpec.morph_targets[sid];
            var w = typeof eff[sid] === 'number' ? eff[sid] : 0;

            if (spec.mode === 'lin_sag') {
              var gamma = typeof derived[sid + '.__sag_gamma'] === 'number'
                ? derived[sid + '.__sag_gamma']
                : (spec.gamma || 2.0);
              var wSag = w === 0 ? 0 : Math.sign(w) * Math.pow(Math.abs(w), gamma);
              var useContact = !!(ctx.state.bellyContactVariant && spec.variants && spec.variants.contact && byNameBody[spec.variants.contact]);

              if (byNameBody[spec.lin_target]) {
                byNameBody[spec.lin_target].influence = useContact ? 0 : w;
              }
              if (spec.variants && spec.variants.contact && byNameBody[spec.variants.contact]) {
                byNameBody[spec.variants.contact].influence = useContact ? w : 0;
              }
              if (spec.sag_target && byNameBody[spec.sag_target]) {
                byNameBody[spec.sag_target].influence = wSag;
              }
            } else if (byNameBody[spec.lin_target]) {
              byNameBody[spec.lin_target].influence = w;
            }
          });
        }
      } else if (mesh.metadata && mesh.metadata.packCategory === 'head') {
        if (!mtm || mtm.numTargets === 0) return;
        var byNameHead = {};
        for (var hi = 0; hi < mtm.numTargets; hi++) {
          var ht = mtm.getTarget(hi);
          if (ht && ht.name) byNameHead[ht.name] = ht;
        }
        Object.keys(byNameHead).forEach(function (targetName) {
          var wHead = typeof eff[targetName] === 'number' ? eff[targetName] : (raw[targetName] || 0);
          byNameHead[targetName].influence = wHead;
        });
      }
    });

    // 2. Non-destructive live bone scalers (Root stature, Ear species/span, Tail species/length, Wing span)
    var morphs = ctx.state.morphs || {};
    var eq = ctx.state.equipped || {};
    var rn = ctx.rigNodes || {};
    if (rn.Root) rn.Root.scaling.setAll(morphs.height || 1.0);

    var earScale = morphs.ears || 1.0;
    var earPreset = EAR_SPECIES_PRESETS[eq.ears] || { scale: [1, 1, 1], rotL: [0, 0, 0], rotR: [0, 0, 0] };
    if (rn.Ear_L) {
      rn.Ear_L.scaling.set(
        earPreset.scale[0] * earScale,
        earPreset.scale[1] * earScale,
        earPreset.scale[2] * earScale
      );
      if (rn.Ear_L.rotation) {
        rn.Ear_L.rotation.set(earPreset.rotL[0], earPreset.rotL[1], earPreset.rotL[2]);
      }
    }
    if (rn.Ear_R) {
      rn.Ear_R.scaling.set(
        earPreset.scale[0] * earScale,
        earPreset.scale[1] * earScale,
        earPreset.scale[2] * earScale
      );
      if (rn.Ear_R.rotation) {
        rn.Ear_R.rotation.set(earPreset.rotR[0], earPreset.rotR[1], earPreset.rotR[2]);
      }
    }

    var tailScale = morphs.tail || 1.0;
    var tailPreset = TAIL_SPECIES_PRESETS[eq.tail] || { scale: [1, 1, 1], rot: [0, 0, 0] };
    if (rn.Tail_1) {
      rn.Tail_1.scaling.set(
        tailPreset.scale[0],
        tailPreset.scale[1],
        tailPreset.scale[2] * tailScale
      );
      if (rn.Tail_1.rotation) {
        rn.Tail_1.rotation.set(tailPreset.rot[0], tailPreset.rot[1], tailPreset.rot[2]);
      }
    }

    var wingScale = morphs.wings || 1.0;
    if (rn.Wing_L1) rn.Wing_L1.scaling.setAll(wingScale);
    if (rn.Wing_R1) rn.Wing_R1.scaling.setAll(wingScale);

    // 3. Update live coupling & vocabulary-only inspector UI
    updateCouplingInspectorDom(bodySpec, raw, evalRes, activeBodyMesh);
    return evalRes;
  }

  function updateCouplingInspectorDom(bodySpec, raw, evalRes, bodyMesh) {
    if (typeof document === 'undefined') return;
    var substrates = (bodyMesh && bodyMesh.metadata && bodyMesh.metadata.substrates) || null;
    var cpuComposed = Boolean(bodyMesh && bodyMesh.metadata && bodyMesh.metadata.cpuComposed);
    var baseBadge = document.getElementById('lbl-active-pack-base');
    if (baseBadge && bodySpec) {
      baseBadge.textContent = bodySpec.id + ' (' + bodySpec.morph_target_count + ' morphs' + (cpuComposed ? ' • CPU staged' : ' • GPU') + ')';
    }

    var readout = document.getElementById('af-coupling-readout');
    if (readout && evalRes) {
      var eff = evalRes.sliders || evalRes.effective || {};
      var derived = evalRes.derived || {};
      var wBelly = eff['body.belly.protrusion'] || 0;
      var gamma = derived['body.belly.protrusion.__sag_gamma'] ?? 2.0;
      var wSag = wBelly > 0 ? Math.pow(wBelly, gamma) : 0;
      var coreShare = typeof derived['power_belly.core_share'] === 'number' ? derived['power_belly.core_share'] : 0;
      var drapeShare = typeof derived['power_belly.drape_share'] === 'number' ? derived['power_belly.drape_share'] : 1;
      var warnMsgs = (evalRes.warnings || [])
        .map(function (w) { return typeof w === 'string' ? w : (w && w.message) || ''; })
        .filter(Boolean);
      var html =
        '<div class="flex justify-between"><span>belly LIN / SAG (γ=' + gamma.toFixed(2) + '):</span>' +
        '<span class="text-cyan-300">' + wBelly.toFixed(2) + ' / ' + wSag.toFixed(2) + '</span></div>' +
        '<div class="flex justify-between"><span>core / drape / tissue:</span>' +
        '<span class="text-cyan-200">' +
          coreShare.toFixed(2) + ' / ' +
          drapeShare.toFixed(2) + ' / ' +
          (derived['tissue.level'] || 0).toFixed(2) +
        '</span></div>' +
        '<div class="flex justify-between"><span>bara / muscle / chest:</span>' +
        '<span class="text-emerald-300">' +
          (eff['body.build.bara_strongman'] || 0).toFixed(2) + ' / ' +
          (eff['body.build.muscle'] || 0).toFixed(2) + ' / ' +
          (eff['body.build.chest_width'] || 0).toFixed(2) +
        '</span></div>' +
        '<div class="flex justify-between"><span>abs / pecs / neck:</span>' +
        '<span class="text-amber-300">' +
          (eff['body.definition.flat_abs'] || 0).toFixed(2) + ' / ' +
          (eff['body.definition.pecs_crease'] || 0).toFixed(2) + ' / ' +
          (eff['body.neck.mass'] || 0).toFixed(2) +
        '</span></div>';
      if (warnMsgs.length > 0) {
        html += '<div class="text-rose-300 pt-1 border-t border-slate-800">⚠️ ' + warnMsgs[0] + '</div>';
      }
      readout.innerHTML = html;
    }

    // List active vocabulary-only sliders (non-zero canonical sliders without geometry on current base)
    var vocabCountEl = document.getElementById('lbl-vocab-only-count');
    var vocabListEl = document.getElementById('lbl-vocab-only-list');
    if (vocabCountEl && vocabListEl && bodySpec) {
      var instanced = new Set(bodySpec.instanced_sliders || []);
      var bundle = getBundle();
      if (bundle && bundle.bases && bundle.bases.heads && bundle.bases.heads.neutral_base_head_v5) {
        (bundle.bases.heads.neutral_base_head_v5.instanced_sliders || []).forEach(function (s) {
          instanced.add(s);
        });
      }
      // Gate each coupled driver on whether its backing substrate or target geometry is loaded
      var composer = getBodyComposer();
      var coupledDrivers;
      if (composer && typeof composer.resolveSupportedCoupledDrivers === 'function') {
        coupledDrivers = composer.resolveSupportedCoupledDrivers(
          instanced,
          substrates,
          bundle ? bundle.couplings : [],
          cpuComposed
        );
      } else {
        coupledDrivers = new Set();
        if (
          instanced.has('body.definition.back') ||
          instanced.has('body.definition.flat_abs') ||
          instanced.has('body.definition.pecs_crease') ||
          instanced.has('body.definition.traps_valleys')
        ) {
          coupledDrivers.add('body.definition.dial');
        }
      }
      var effMap = (evalRes && (evalRes.sliders || evalRes.effective)) || raw || {};
      var activeVocabOnly = [];
      Object.keys(effMap).sort().forEach(function (sid) {
        var val = effMap[sid];
        if (Math.abs(val) > 1e-3 && !instanced.has(sid) && !coupledDrivers.has(sid)) {
          activeVocabOnly.push(sid + '=' + val.toFixed(2));
        }
      });
      vocabCountEl.textContent = activeVocabOnly.length + ' active';
      if (activeVocabOnly.length > 0) {
        vocabListEl.textContent = activeVocabOnly.slice(0, 8).join(', ') +
          (activeVocabOnly.length > 8 ? ' (+' + (activeVocabOnly.length - 8) + ' more)' : '');
        vocabListEl.className = 'text-amber-200 font-mono-code leading-tight';
      } else {
        vocabListEl.textContent = 'All active sliders are instanced on ' + bodySpec.id + ' + neutral_base_head_v5.';
        vocabListEl.className = 'text-slate-400 font-mono-code leading-tight';
      }
    }
  }

  function applyLiveColors(dirtyColors, options) {
    if (!ctx) return;
    if (!(options && options.skipMaterials) && typeof ctx.updateMaterialsFromState === 'function') {
      ctx.updateMaterialsFromState();
    }
    var BABYLON = window.BABYLON;
    var dirtySet = normalizeDirtyColorSet(dirtyColors);
    var activeSpecies = ctx.state ? ctx.state.activeSpecies : null;
    var palette = parseLiveColorsPalette();
    var meshes = ctx.getAvatarMeshes();
    meshes.forEach(function (m) {
      if (!m || !m.metadata || !m.metadata.authoredPack || !m.metadata.colorRole) return;
      var role = m.metadata.colorRole;
      if (CONSTANT_COLOR_ROLES[role]) {
        var hasColors = !!m.metadata.coatColors && (
          typeof m.isVerticesDataPresent === 'function'
            ? m.isVerticesDataPresent(BABYLON.VertexBuffer.ColorKind)
            : !!m.getVerticesData(BABYLON.VertexBuffer.ColorKind)
        );
        if (hasColors) return;
      } else if (!isRoleAffectedByColors(role, dirtySet, activeSpecies)) {
        return;
      }
      var cols = computeMeshCoatColors(m, role, palette);
      if (cols) {
        m.metadata.coatColors = cols;
        if (!ctx.state.showWeightHeatmap) {
          var hasMask = false;
          if (m.metadata.sculptCache && m.metadata.sculptCache.sculptMask) {
            var mask = m.metadata.sculptCache.sculptMask;
            for (var mi = 0; mi < mask.length; mi++) {
              if (mask[mi] > 1e-4) { hasMask = true; break; }
            }
          }
          if (hasMask && ctx.sculptController && typeof ctx.sculptController.refreshMeshMaskColors === 'function') {
            ctx.sculptController.refreshMeshMaskColors(m);
          } else {
            writeMeshColors(m, cols);
          }
        }
      }
    });
    if (ctx.state.showWeightHeatmap && typeof ctx.refreshSkinWeightHeatmapView === 'function') {
      ctx.refreshSkinWeightHeatmapView();
    }
  }

  function tagProceduralMeshes(startIdx, slotLabel) {
    var meshes = ctx.getAvatarMeshes();
    for (var i = startIdx; i < meshes.length; i++) {
      var m = meshes[i];
      m.metadata = m.metadata || {};
      m.metadata.previewScaffolding = true;
      m.metadata.assetSource = 'preview_scaffolding';
      m.metadata.scaffoldingSlot = slotLabel;
    }
  }

  // Shared Preview Scaffolding blockouts ONLY for unauthored fantasy/cyber/SoS slots
  function buildScaffoldingProtogenHead() {
    var BABYLON = window.BABYLON;
    var scene = ctx.scene;
    var mats = ctx.materials;
    var mScale = (ctx.state.morphs && ctx.state.morphs.muzzle) || 1.0;

    var visor = BABYLON.MeshBuilder.CreateSphere('scaff_protoVisor', {
      diameterX: 0.19, diameterY: 0.17, diameterZ: 0.28 * mScale, segments: 18
    }, scene);
    visor.position.set(0, 0.055, 0.08 * mScale);
    ctx.attachPartMesh(visor, 'Head', mats.visorGlass);

    var cowl = BABYLON.MeshBuilder.CreateSphere('scaff_protoCowl', {
      diameterX: 0.20, diameterY: 0.18, diameterZ: 0.18, segments: 16
    }, scene);
    cowl.position.set(0, 0.065, -0.02);
    ctx.attachPartMesh(cowl, 'Head', mats.accent);

    [-1, 1].forEach(function (side) {
      var pod = BABYLON.MeshBuilder.CreateCylinder('scaff_protoCheek_' + side, {
        diameter: 0.068, height: 0.028, tessellation: 16
      }, scene);
      pod.rotation.z = Math.PI / 2;
      pod.position.set(side * 0.095, 0.04, 0.02);
      ctx.attachPartMesh(pod, 'Head', mats.glow);

      var eye = BABYLON.MeshBuilder.CreateSphere('scaff_protoEye_' + side, {
        diameterX: 0.048, diameterY: 0.024, diameterZ: 0.018, segments: 12
      }, scene);
      eye.position.set(side * 0.058, 0.068, 0.17 * mScale);
      eye.rotation.y = side * 0.34;
      ctx.attachPartMesh(eye, 'Head', mats.glow);
    });

    var mouthPts = [
      new BABYLON.Vector3(-0.045, 0.012, 0.16 * mScale),
      new BABYLON.Vector3(0.0, 0.004, 0.20 * mScale),
      new BABYLON.Vector3(0.045, 0.012, 0.16 * mScale)
    ];
    var mouth = BABYLON.MeshBuilder.CreateTube('scaff_protoMouth', {
      path: mouthPts, radius: 0.005, tessellation: 10, cap: BABYLON.Mesh.CAP_ALL
    }, scene);
    ctx.attachPartMesh(mouth, 'Jaw', mats.glow);
  }

  function buildScaffoldingProtogenEars() {
    var BABYLON = window.BABYLON;
    var scene = ctx.scene;
    var mats = ctx.materials;
    ['L', 'R'].forEach(function (sideKey) {
      var s = sideKey === 'L' ? 1 : -1;
      var fin = BABYLON.MeshBuilder.CreateCylinder('scaff_cyberEar_' + sideKey, {
        diameterTop: 0.008, diameterBottom: 0.055, height: 0.22, tessellation: 12
      }, scene);
      fin.position.set(s * 0.03, 0.09, -0.03);
      fin.rotation.z = -s * 0.28;
      fin.rotation.x = -0.22;
      ctx.attachPartMesh(fin, 'Ear_' + sideKey, mats.accent);

      var strip = BABYLON.MeshBuilder.CreateCylinder('scaff_cyberEarGlow_' + sideKey, {
        diameterTop: 0.004, diameterBottom: 0.016, height: 0.18, tessellation: 8
      }, scene);
      strip.position.set(s * 0.03, 0.09, -0.015);
      strip.rotation.z = -s * 0.28;
      strip.rotation.x = -0.22;
      ctx.attachPartMesh(strip, 'Ear_' + sideKey, mats.glow);
    });
  }

  function buildScaffoldingProtogenTorso() {
    var BABYLON = window.BABYLON;
    var scene = ctx.scene;
    var mats = ctx.materials;
    var cuirass = BABYLON.MeshBuilder.CreateSphere('scaff_cyberCuirass', {
      diameterX: 0.31, diameterY: 0.24, diameterZ: 0.22, segments: 16
    }, scene);
    cuirass.position.set(0, 0.08, 0.025);
    ctx.attachPartMesh(cuirass, 'Chest', mats.accent);

    var coreRing = BABYLON.MeshBuilder.CreateTorus('scaff_cyberCoreRing', {
      diameter: 0.11, thickness: 0.018, tessellation: 28
    }, scene);
    coreRing.rotation.x = Math.PI / 2;
    coreRing.position.set(0, 0.09, 0.13);
    ctx.attachPartMesh(coreRing, 'Chest', mats.claws);

    var coreGem = BABYLON.MeshBuilder.CreateSphere('scaff_cyberCoreGem', {
      diameterX: 0.075, diameterY: 0.075, diameterZ: 0.035, segments: 14
    }, scene);
    coreGem.position.set(0, 0.09, 0.135);
    ctx.attachPartMesh(coreGem, 'Chest', mats.glow);
  }

  function buildScaffoldingArm(armId, sideKey, s) {
    var BABYLON = window.BABYLON;
    var scene = ctx.scene;
    var mats = ctx.materials;
    var isCyber = armId === 'arm_cyber';
    var matMain = isCyber ? mats.accent : mats.organicSkin;

    var upper = BABYLON.MeshBuilder.CreateTube('scaff_upperArm_' + sideKey, {
      path: [new BABYLON.Vector3(0, 0, 0), new BABYLON.Vector3(s * 0.15, -0.175, -0.01)],
      radiusFunction: function (i) { return i === 0 ? 0.056 : 0.044; },
      tessellation: 14, cap: BABYLON.Mesh.CAP_ALL
    }, scene);
    ctx.attachPartMesh(upper, 'Shoulder_' + sideKey, matMain);

    var fore = BABYLON.MeshBuilder.CreateTube('scaff_foreArm_' + sideKey, {
      path: [new BABYLON.Vector3(0, 0, 0), new BABYLON.Vector3(s * 0.11, -0.145, 0.18)],
      radiusFunction: function (i) { return i === 0 ? 0.045 : 0.034; },
      tessellation: 14, cap: BABYLON.Mesh.CAP_ALL
    }, scene);
    ctx.attachPartMesh(fore, 'Elbow_' + sideKey, matMain);

    if (isCyber) {
      var cuff = BABYLON.MeshBuilder.CreateTorus('scaff_wristCuff_' + sideKey, {
        diameter: 0.082, thickness: 0.014, tessellation: 20
      }, scene);
      ctx.attachPartMesh(cuff, 'Wrist_' + sideKey, mats.glow);
    }

    var hand = BABYLON.MeshBuilder.CreateSphere('scaff_palm_' + sideKey, {
      diameterX: 0.075, diameterY: 0.085, diameterZ: 0.055, segments: 12
    }, scene);
    hand.position.set(s * 0.03, -0.03, 0.03);
    ctx.attachPartMesh(hand, 'Wrist_' + sideKey, armId === 'arm_gryphon' ? mats.claws : mats.accent);

    // Articulated fingers + thumb skinned to the 3-phalanx digit chains
    // (ported from the per-page inline studio, #74).
    var fingerMat = armId === 'arm_gryphon' ? mats.claws : mats.accent;
    var fingerSpecs = [
      { name: 'Index',  len2: 0.036, len3: 0.028, rad: 0.0135 },
      { name: 'Middle', len2: 0.038, len3: 0.030, rad: 0.0140 },
      { name: 'Ring',   len2: 0.036, len3: 0.028, rad: 0.0130 },
      { name: 'Pinky',  len2: 0.030, len3: 0.024, rad: 0.0115 }
    ];
    fingerSpecs.forEach(function (fg) {
      var b1 = fg.name + '1_' + sideKey;
      var b3 = fg.name + '3_' + sideKey;
      var finger = BABYLON.MeshBuilder.CreateTube('finger_' + fg.name + '_' + sideKey, {
        path: [
          new BABYLON.Vector3(0, 0, 0),
          new BABYLON.Vector3(s * 0.006, -fg.len2, 0.004),
          new BABYLON.Vector3(s * 0.002, -(fg.len2 + fg.len3), 0.008),
          new BABYLON.Vector3(0, -(fg.len2 + fg.len3 + 0.020), 0.010)
        ],
        radiusFunction: function (idx) { return fg.rad - idx * 0.0020; },
        tessellation: 6,
        cap: BABYLON.Mesh.CAP_ALL
      }, scene);
      ctx.attachPartMesh(finger, b1, fingerMat, 'arm' + sideKey);
      var claw = BABYLON.MeshBuilder.CreateCylinder('handClaw_' + fg.name + '_' + sideKey, {
        diameterTop: 0.002, diameterBottom: 0.013, height: 0.036, tessellation: 6
      }, scene);
      claw.position.set(0, -0.028, 0.004);
      claw.rotation.z = Math.PI - s * 0.16;
      ctx.attachPartMesh(claw, b3, mats.claws, 'arm' + sideKey);
    });
    var thumb = BABYLON.MeshBuilder.CreateTube('thumb_' + sideKey, {
      path: [
        new BABYLON.Vector3(0, 0, 0),
        new BABYLON.Vector3(s * 0.008, -0.026, 0.018),
        new BABYLON.Vector3(s * 0.012, -0.048, 0.032),
        new BABYLON.Vector3(s * 0.014, -0.064, 0.042)
      ],
      radiusFunction: function (idx) { return 0.014 - idx * 0.0018; },
      tessellation: 6,
      cap: BABYLON.Mesh.CAP_ALL
    }, scene);
    ctx.attachPartMesh(thumb, 'Thumb1_' + sideKey, fingerMat, 'arm' + sideKey);
    var thumbClaw = BABYLON.MeshBuilder.CreateCylinder('thumbClaw_' + sideKey, {
      diameterTop: 0.002, diameterBottom: 0.012, height: 0.028, tessellation: 6
    }, scene);
    thumbClaw.position.set(s * 0.003, -0.022, 0.014);
    thumbClaw.rotation.x = 0.55;
    thumbClaw.rotation.z = Math.PI - s * 0.18;
    ctx.attachPartMesh(thumbClaw, 'Thumb3_' + sideKey, mats.claws, 'arm' + sideKey);
  }

  function buildScaffoldingLeg(legId, sideKey, s) {
    var BABYLON = window.BABYLON;
    var scene = ctx.scene;
    var mats = ctx.materials;
    var isCyber = legId === 'leg_cyber';
    var matMain = isCyber ? mats.accent : mats.organicSkin;

    var thigh = BABYLON.MeshBuilder.CreateTube('scaff_thigh_' + sideKey, {
      path: [new BABYLON.Vector3(0, 0, 0), new BABYLON.Vector3(0, -0.37, 0.014)],
      radiusFunction: function (i) { return i === 0 ? 0.095 : 0.062; },
      tessellation: 16, cap: BABYLON.Mesh.CAP_ALL
    }, scene);
    ctx.attachPartMesh(thigh, 'Hip_' + sideKey, matMain);

    var calf = BABYLON.MeshBuilder.CreateTube('scaff_calf_' + sideKey, {
      path: [new BABYLON.Vector3(0, 0, 0), new BABYLON.Vector3(0, -0.395, -0.042)],
      radiusFunction: function (i) { return i === 0 ? 0.060 : 0.040; },
      tessellation: 16, cap: BABYLON.Mesh.CAP_ALL
    }, scene);
    ctx.attachPartMesh(calf, 'Knee_' + sideKey, matMain);

    var foot = BABYLON.MeshBuilder.CreateSphere('scaff_foot_' + sideKey, {
      diameterX: 0.095, diameterY: 0.065, diameterZ: 0.16, segments: 14
    }, scene);
    foot.position.set(0, -0.03, 0.06);
    ctx.attachPartMesh(foot, 'Ankle_' + sideKey, legId === 'leg_gryphon' ? mats.claws : mats.accent);
  }

  function buildScaffoldingWings(wingsId) {
    var BABYLON = window.BABYLON;
    var scene = ctx.scene;
    var mats = ctx.materials;
    ['L', 'R'].forEach(function (sideKey) {
      var s = sideKey === 'L' ? 1 : -1;
      var b1 = 'Wing_' + sideKey + '1';
      var b2 = 'Wing_' + sideKey + '2';

      var wingArm = BABYLON.MeshBuilder.CreateTube('scaff_wingArm_' + sideKey, {
        path: [
          new BABYLON.Vector3(0, 0, 0),
          new BABYLON.Vector3(s * 0.18, 0.10, -0.03),
          new BABYLON.Vector3(s * 0.34, 0.16, -0.06)
        ],
        radiusFunction: function (i) { return 0.030 - i * 0.005; },
        tessellation: 12, cap: BABYLON.Mesh.CAP_ALL
      }, scene);
      ctx.attachPartMesh(wingArm, b1, wingsId === 'wing_holo' ? mats.accent : mats.organicSkin);

      var wingOuter = BABYLON.MeshBuilder.CreateTube('scaff_wingOuter_' + sideKey, {
        path: [
          new BABYLON.Vector3(0, 0, 0),
          new BABYLON.Vector3(s * 0.26, 0.10, -0.02),
          new BABYLON.Vector3(s * 0.54, -0.03, -0.05)
        ],
        radiusFunction: function (i) { return 0.022 - i * 0.006; },
        tessellation: 12, cap: BABYLON.Mesh.CAP_ALL
      }, scene);
      ctx.attachPartMesh(wingOuter, b2, wingsId === 'wing_holo' ? mats.claws : mats.organicSkin);

      for (var f = 0; f < 8; f++) {
        var u = f / 7;
        var featherLen = 0.38 - Math.abs(u - 0.35) * 0.22;
        var pinion = BABYLON.MeshBuilder.CreateSphere('scaff_wingPinion_' + sideKey + '_' + f, {
          diameterX: 0.068, diameterY: featherLen, diameterZ: 0.015, segments: 10
        }, scene);
        pinion.position.set(s * (0.04 + u * 0.48), -featherLen * 0.40, -0.035 - f * 0.002);
        pinion.rotation.z = s * (0.14 + u * 0.55);
        var pMat = wingsId === 'wing_holo' ? mats.glow : (wingsId === 'wing_dragon' ? mats.wingMembrane : (f % 2 === 0 ? mats.secondary : mats.organicSkin));
        ctx.attachPartMesh(pinion, b2, pMat);
      }
    });
  }

  function buildScaffoldingTail(tailId) {
    var BABYLON = window.BABYLON;
    var scene = ctx.scene;
    var mats = ctx.materials;
    if (tailId === 'tail_gryphon') {
      for (var f = -2; f <= 2; f++) {
        var plume = BABYLON.MeshBuilder.CreateSphere('scaff_gryphTail_' + f, {
          diameterX: 0.075, diameterY: 0.016, diameterZ: 0.46, segments: 12
        }, scene);
        plume.rotation.y = f * 0.14;
        plume.rotation.x = -0.18;
        plume.position.set(f * 0.035, -0.03, -0.22);
        ctx.attachPartMesh(plume, 'Tail_1', Math.abs(f) % 2 === 0 ? mats.secondary : mats.organicSkin);
      }
      return;
    }

    var isCyber = tailId === 'tail_cyber';
    ['Tail_1', 'Tail_2', 'Tail_3'].forEach(function (boneName, idx) {
      var r0 = 0.068 * (1 - idx * 0.26);
      var r1 = 0.050 * (1 - idx * 0.28);
      var seg = BABYLON.MeshBuilder.CreateTube('scaff_tailSeg_' + idx, {
        path: [new BABYLON.Vector3(0, 0, 0), new BABYLON.Vector3(0, idx === 2 ? 0.02 : -0.02, -0.21)],
        radiusFunction: function (k) { return k === 0 ? r0 : r1; },
        tessellation: 14, cap: BABYLON.Mesh.CAP_ALL
      }, scene);
      ctx.attachPartMesh(seg, boneName, isCyber ? (idx === 2 ? mats.glow : mats.accent) : mats.organicSkin);
    });
  }

  function buildScaffoldingPelvis(pelvisId) {
    var BABYLON = window.BABYLON;
    var scene = ctx.scene;
    var mats = ctx.materials;
    var sos = ctx.state.sos || {};
    var girth = sos.girth || 1.0;
    var len = sos.length || 1.0;

    if (pelvisId === 'pelvis_bulge') {
      var bulge = BABYLON.MeshBuilder.CreateSphere('scaff_pelvicBulge', {
        diameterX: 0.11 * girth, diameterY: 0.11 * girth, diameterZ: 0.085 * girth, segments: 14
      }, scene);
      bulge.position.set(0, -0.01, 0.015);
      ctx.attachPartMesh(bulge, 'GenBase', mats.secondary);
      return;
    }

    if (!ctx.state.adultContentEnabled) return;

    var basePouch = BABYLON.MeshBuilder.CreateSphere('scaff_sosBase', {
      diameterX: 0.082 * (sos.scrot || 1.0), diameterY: 0.072 * (sos.scrot || 1.0), diameterZ: 0.068 * (sos.scrot || 1.0), segments: 12
    }, scene);
    ctx.attachPartMesh(basePouch, 'GenScrot', mats.accent);

    ['Gen01', 'Gen02', 'Gen03', 'Gen04'].forEach(function (bName, idx) {
      var r = Math.max(0.010, 0.026 * girth * (1 - idx * 0.18));
      var seg = BABYLON.MeshBuilder.CreateTube('scaff_sosSeg_' + idx, {
        path: [new BABYLON.Vector3(0, 0, 0), new BABYLON.Vector3(0, 0, 0.042 * len)],
        radius: r, tessellation: 12, cap: BABYLON.Mesh.CAP_ALL
      }, scene);
      ctx.attachPartMesh(seg, bName, pelvisId === 'pelvis_draconic' ? mats.claws : mats.secondary);
    });
  }

  function computeCoatColorSignature() {
    if (!ctx || !ctx.state) return '';
    var c = ctx.state.colors || {};
    return [
      c.primary || '',
      c.secondary || '',
      c.accent || '',
      c.glow || '',
      c.claws || '',
      ctx.state.activeSpecies || ''
    ].join('|');
  }

  function nextSlotToken(slotName) {
    var next = (slotTokens.get(slotName) || 0) + 1;
    slotTokens.set(slotName, next);
    return next;
  }

  function disposeMeshes(meshes) {
    if (!Array.isArray(meshes)) return;
    for (var i = 0; i < meshes.length; i++) {
      var m = meshes[i];
      if (m && !m.isDisposed()) m.dispose();
    }
  }

  function isMountedSlotAlive(entry) {
    if (!entry || !Array.isArray(entry.meshes)) return false;
    for (var i = 0; i < entry.meshes.length; i++) {
      var m = entry.meshes[i];
      if (!m || m.isDisposed()) return false;
    }
    return true;
  }

  function expandTargetSlots(slotNames) {
    if (!slotNames || !slotNames.length) {
      return new Set(SLOT_ORDER);
    }
    var out = new Set();
    for (var i = 0; i < slotNames.length; i++) {
      var name = slotNames[i];
      if (UI_SLOT_EXPANSION[name]) {
        var expanded = UI_SLOT_EXPANSION[name];
        for (var j = 0; j < expanded.length; j++) {
          out.add(expanded[j]);
        }
      } else if (SLOT_ORDER.indexOf(name) >= 0) {
        out.add(name);
      }
    }
    return out;
  }

  function syncGenitalRigNodes() {
    if (!ctx || !ctx.rigNodes) return;
    var rn = ctx.rigNodes;
    var sos = (ctx.state && ctx.state.sos) || {};
    var morphs = (ctx.state && ctx.state.morphs) || {};
    var sosLen = typeof sos.length === 'number' ? sos.length : 1.0;
    var sosScrot = typeof sos.scrot === 'number' ? sos.scrot : 1.0;
    var torsoScale = typeof morphs.torso === 'number' ? morphs.torso : 1.0;
    if (rn.GenBase) rn.GenBase.position.set(0, -0.08, 0.135 * torsoScale);
    if (rn.GenScrot) rn.GenScrot.position.set(0, -0.04 * sosScrot, 0.01);
    if (rn.Gen01) rn.Gen01.position.set(0, 0.005, 0.03 * sosLen);
    if (rn.Gen02) rn.Gen02.position.set(0, -0.005, 0.055 * sosLen);
    if (rn.Gen03) rn.Gen03.position.set(0, 0.00, 0.055 * sosLen);
    if (rn.Gen04) rn.Gen04.position.set(0, 0.005, 0.045 * sosLen);
  }

  function computeDesiredSlotPlan() {
    var state = ctx.state;
    var eq = state.equipped || {};
    var acc = state.accessories || {};
    var sos = state.sos || {};
    var morphs = state.morphs || {};
    var bodySpec = resolveBodySpec(state.baseBody);
    var bundle = getBundle();
    var headSpec = bundle && bundle.bases && bundle.bases.heads && bundle.bases.heads.neutral_base_head_v5;

    var useAuthoredHead = (eq.head !== 'head_protogen');
    var hideBuiltInEars = (eq.ears !== 'ears_dragon');
    var usePawHandL = (eq.armL === 'arm_paw');
    var usePawHandR = (eq.armR === 'arm_paw');
    var useDigiL = (eq.legL === 'leg_digitigrade');
    var useDigiR = (eq.legR === 'leg_digitigrade');
    var usePawFootL = (eq.legL === 'paw_foot_digi');
    var usePawFootR = (eq.legR === 'paw_foot_digi');
    var useAuthoredTail = (eq.tail === 'tail_fennec' || eq.tail === 'tail_wolf' || eq.tail === 'tail_leopard' || eq.tail === 'tail_canine_bushy');
    var procArmL = (eq.armL === 'arm_cyber' || eq.armL === 'arm_dragon' || eq.armL === 'arm_gryphon');
    var procArmR = (eq.armR === 'arm_cyber' || eq.armR === 'arm_dragon' || eq.armR === 'arm_gryphon');
    var procLegL = (eq.legL === 'leg_cyber' || eq.legL === 'leg_dragon' || eq.legL === 'leg_gryphon');
    var procLegR = (eq.legR === 'leg_cyber' || eq.legR === 'leg_dragon' || eq.legR === 'leg_gryphon');

    var slots = {};

    // Authored GLB slots
    slots.body = bodySpec ? {
      kind: 'authored',
      specKey: 'body:' + bodySpec.id + ':' + bodySpec.glb,
      packs: [{ relPath: bodySpec.glb, category: 'body', filterFn: null }],
      bodySpec: bodySpec
    } : { kind: 'authored', specKey: null, packs: [] };

    slots.head = (useAuthoredHead && headSpec) ? {
      kind: 'authored',
      specKey: 'head:' + headSpec.glb + ':hideBuiltInEars=' + (hideBuiltInEars ? '1' : '0'),
      packs: [{
        relPath: headSpec.glb,
        category: 'head',
        filterFn: function (m) {
          if (hideBuiltInEars && (m.name.indexOf('Ear_L') >= 0 || m.name.indexOf('Ear_R') >= 0)) {
            return false;
          }
          return true;
        }
      }]
    } : { kind: 'authored', specKey: null, packs: [] };

    if (eq.ears === 'ears_dragon' || eq.ears === 'horns_curved_pair') {
      slots.ears = {
        kind: 'authored',
        specKey: 'horns:packs/parts/horns_curved_pair.glb',
        packs: [{ relPath: 'packs/parts/horns_curved_pair.glb', category: 'horns', filterFn: null }]
      };
    } else if (eq.ears !== 'ears_protogen') {
      slots.ears = {
        kind: 'authored',
        specKey: 'ears:packs/parts/ear_canine_upright_L.glb+packs/parts/ear_canine_upright_R.glb',
        packs: [
          { relPath: 'packs/parts/ear_canine_upright_L.glb', category: 'ears', filterFn: null },
          { relPath: 'packs/parts/ear_canine_upright_R.glb', category: 'ears', filterFn: null }
        ]
      };
    } else {
      slots.ears = { kind: 'authored', specKey: null, packs: [] };
    }

    slots.cheekTufts = acc.cheekTufts ? {
      kind: 'authored',
      specKey: 'tufts:packs/parts/fur_cheek_tufts.glb',
      packs: [{ relPath: 'packs/parts/fur_cheek_tufts.glb', category: 'tufts', filterFn: null }]
    } : { kind: 'authored', specKey: null, packs: [] };

    slots.chestRuff = acc.chestRuff ? {
      kind: 'authored',
      specKey: 'tufts:packs/parts/fur_chest_ruff.glb',
      packs: [{ relPath: 'packs/parts/fur_chest_ruff.glb', category: 'tufts', filterFn: null }]
    } : { kind: 'authored', specKey: null, packs: [] };

    slots.earTufts = (acc.earTufts && eq.ears !== 'ears_protogen') ? {
      kind: 'authored',
      specKey: 'tufts:packs/parts/fur_ear_tufts.glb',
      packs: [{ relPath: 'packs/parts/fur_ear_tufts.glb', category: 'tufts', filterFn: null }]
    } : { kind: 'authored', specKey: null, packs: [] };

    slots.handL = usePawHandL ? {
      kind: 'authored',
      specKey: 'hand:packs/parts/paw_hand_L.glb',
      packs: [{ relPath: 'packs/parts/paw_hand_L.glb', category: 'hand', filterFn: null }]
    } : { kind: 'authored', specKey: null, packs: [] };

    slots.handR = usePawHandR ? {
      kind: 'authored',
      specKey: 'hand:packs/parts/paw_hand_R.glb',
      packs: [{ relPath: 'packs/parts/paw_hand_R.glb', category: 'hand', filterFn: null }]
    } : { kind: 'authored', specKey: null, packs: [] };

    if (useDigiL) {
      slots.legL = {
        kind: 'authored',
        specKey: 'leg:packs/parts/legs_digitigrade_l.glb',
        packs: [{ relPath: 'packs/parts/legs_digitigrade_l.glb', category: 'leg', filterFn: null }]
      };
    } else if (eq.legL === 'paw_foot_digi') {
      slots.legL = {
        kind: 'authored',
        specKey: 'foot:packs/parts/paw_foot_digi_L.glb',
        packs: [{ relPath: 'packs/parts/paw_foot_digi_L.glb', category: 'foot', filterFn: null }]
      };
    } else {
      slots.legL = { kind: 'authored', specKey: null, packs: [] };
    }

    if (useDigiR) {
      slots.legR = {
        kind: 'authored',
        specKey: 'leg:packs/parts/legs_digitigrade_r.glb',
        packs: [{ relPath: 'packs/parts/legs_digitigrade_r.glb', category: 'leg', filterFn: null }]
      };
    } else if (eq.legR === 'paw_foot_digi') {
      slots.legR = {
        kind: 'authored',
        specKey: 'foot:packs/parts/paw_foot_digi_R.glb',
        packs: [{ relPath: 'packs/parts/paw_foot_digi_R.glb', category: 'foot', filterFn: null }]
      };
    } else {
      slots.legR = { kind: 'authored', specKey: null, packs: [] };
    }

    slots.tail = useAuthoredTail ? {
      kind: 'authored',
      specKey: 'tail:packs/parts/tail_canine_bushy.glb',
      packs: [{ relPath: 'packs/parts/tail_canine_bushy.glb', category: 'tail', filterFn: null }]
    } : { kind: 'authored', specKey: null, packs: [] };

    // Procedural Preview Scaffolding slots
    slots['scaff:head'] = !useAuthoredHead ? {
      kind: 'scaffolding',
      specKey: 'scaff:head:' + eq.head + ':muzzle=' + Number(morphs.muzzle || 1.0).toFixed(4),
      tagLabel: 'head:' + eq.head,
      hudLabel: 'Visor Head',
      buildFn: buildScaffoldingProtogenHead
    } : { kind: 'scaffolding', specKey: null };

    slots['scaff:ears'] = (eq.ears === 'ears_protogen') ? {
      kind: 'scaffolding',
      specKey: 'scaff:ears:' + eq.ears,
      tagLabel: 'ears:' + eq.ears,
      hudLabel: 'Cyber Ears',
      buildFn: buildScaffoldingProtogenEars
    } : { kind: 'scaffolding', specKey: null };

    slots['scaff:torso'] = (eq.torso === 'torso_protogen') ? {
      kind: 'scaffolding',
      specKey: 'scaff:torso:' + eq.torso,
      tagLabel: 'torso:' + eq.torso,
      hudLabel: 'Cyber Cuirass',
      buildFn: buildScaffoldingProtogenTorso
    } : { kind: 'scaffolding', specKey: null };

    slots['scaff:armL'] = procArmL ? {
      kind: 'scaffolding',
      specKey: 'scaff:armL:' + eq.armL,
      tagLabel: 'armL:' + eq.armL,
      hudLabel: 'Arm L',
      buildFn: function () { buildScaffoldingArm(eq.armL, 'L', 1); }
    } : { kind: 'scaffolding', specKey: null };

    slots['scaff:armR'] = procArmR ? {
      kind: 'scaffolding',
      specKey: 'scaff:armR:' + eq.armR,
      tagLabel: 'armR:' + eq.armR,
      hudLabel: 'Arm R',
      buildFn: function () { buildScaffoldingArm(eq.armR, 'R', -1); }
    } : { kind: 'scaffolding', specKey: null };

    slots['scaff:legL'] = procLegL ? {
      kind: 'scaffolding',
      specKey: 'scaff:legL:' + eq.legL,
      tagLabel: 'legL:' + eq.legL,
      hudLabel: 'Leg L',
      buildFn: function () { buildScaffoldingLeg(eq.legL, 'L', 1); }
    } : { kind: 'scaffolding', specKey: null };

    slots['scaff:legR'] = procLegR ? {
      kind: 'scaffolding',
      specKey: 'scaff:legR:' + eq.legR,
      tagLabel: 'legR:' + eq.legR,
      hudLabel: 'Leg R',
      buildFn: function () { buildScaffoldingLeg(eq.legR, 'R', -1); }
    } : { kind: 'scaffolding', specKey: null };

    slots['scaff:wings'] = (eq.wings && eq.wings !== 'wing_none') ? {
      kind: 'scaffolding',
      specKey: 'scaff:wings:' + eq.wings,
      tagLabel: 'wings:' + eq.wings,
      hudLabel: 'Wings',
      buildFn: function () { buildScaffoldingWings(eq.wings); }
    } : { kind: 'scaffolding', specKey: null };

    slots['scaff:tail'] = (!useAuthoredTail && eq.tail && eq.tail !== 'tail_none') ? {
      kind: 'scaffolding',
      specKey: 'scaff:tail:' + eq.tail,
      tagLabel: 'tail:' + eq.tail,
      hudLabel: 'Tail',
      buildFn: function () { buildScaffoldingTail(eq.tail); }
    } : { kind: 'scaffolding', specKey: null };

    var pelvisActive = !!(eq.pelvis && eq.pelvis !== 'pelvis_smooth' && (!isPartAdultOnly(eq.pelvis) || state.adultContentEnabled));
    slots['scaff:pelvis'] = pelvisActive ? {
      kind: 'scaffolding',
      specKey: 'scaff:pelvis:' + eq.pelvis +
        ':adult=' + (state.adultContentEnabled ? '1' : '0') +
        ':len=' + Number(sos.length || 1.0).toFixed(4) +
        ':girth=' + Number(sos.girth || 1.0).toFixed(4) +
        ':knot=' + Number(sos.knot || 0).toFixed(2) +
        ':scrot=' + Number(sos.scrot || 1.0).toFixed(4),
      tagLabel: 'pelvis:' + eq.pelvis,
      hudLabel: 'Pelvis Addon',
      buildFn: function () { buildScaffoldingPelvis(eq.pelvis); }
    } : { kind: 'scaffolding', specKey: null };

    var maskOpts = {
      hideLegL: useDigiL || procLegL,
      hideLegR: useDigiR || procLegR,
      hideFootL: usePawFootL,
      hideFootR: usePawFootR,
      hideHandL: usePawHandL,
      hideHandR: usePawHandR,
      hideArmL: procArmL,
      hideArmR: procArmR
    };
    var maskKey = (maskOpts.hideLegL ? '1' : '0') +
                  (maskOpts.hideLegR ? '1' : '0') +
                  (maskOpts.hideFootL ? '1' : '0') +
                  (maskOpts.hideFootR ? '1' : '0') +
                  (maskOpts.hideHandL ? '1' : '0') +
                  (maskOpts.hideHandR ? '1' : '0') +
                  (maskOpts.hideArmL ? '1' : '0') +
                  (maskOpts.hideArmR ? '1' : '0');

    return {
      bodySpec: bodySpec,
      slots: slots,
      maskOpts: maskOpts,
      maskKey: maskKey,
      pelvisActive: pelvisActive
    };
  }

  function assembleAvatarMeshes() {
    var nextMeshes = [];
    for (var i = 0; i < SLOT_ORDER.length; i++) {
      var entry = mountedSlots.get(SLOT_ORDER[i]);
      if (entry && Array.isArray(entry.meshes)) {
        for (var j = 0; j < entry.meshes.length; j++) {
          var m = entry.meshes[j];
          if (m && !m.isDisposed()) {
            nextMeshes.push(m);
          }
        }
      }
    }
    ctx.setAvatarMeshes(nextMeshes);
    return nextMeshes;
  }

  function buildScaffoldingSlotMeshes(slotName, spec) {
    // Temporarily save & zero rig node rotations/scaling so attachPartMesh bakes bind-pose world matrices cleanly
    var savedNodes = [];
    if (ctx.BONE_HIERARCHY && ctx.rigNodes) {
      ctx.BONE_HIERARCHY.forEach(function (def) {
        var n = ctx.rigNodes[def.name];
        if (!n) return;
        savedNodes.push({
          node: n,
          rx: n.rotation.x, ry: n.rotation.y, rz: n.rotation.z,
          sx: n.scaling.x, sy: n.scaling.y, sz: n.scaling.z
        });
        n.rotation.set(0, 0, 0);
        n.rotationQuaternion = null;
        n.scaling.set(1, 1, 1);
      });
    }
    if (slotName === 'scaff:pelvis') {
      syncGenitalRigNodes();
    }

    var beforeLen = ctx.getAvatarMeshes().length;
    try {
      spec.buildFn();
      tagProceduralMeshes(beforeLen, spec.tagLabel);
    } finally {
      for (var i = 0; i < savedNodes.length; i++) {
        var s = savedNodes[i];
        s.node.rotation.set(s.rx, s.ry, s.rz);
        s.node.scaling.set(s.sx, s.sy, s.sz);
      }
    }
    return ctx.getAvatarMeshes().slice(beforeLen);
  }

  function invokeBeginHeadRebuild() {
    var currentHeadSlot = (ctx.state.equipped && ctx.state.equipped.head) || null;
    if (lastBuiltHeadSlot !== null && lastBuiltHeadSlot !== currentHeadSlot) {
      ctx.state.sculptUndo = [];
    } else if (!Array.isArray(ctx.state.sculptUndo)) {
      ctx.state.sculptUndo = [];
    }
    lastBuiltHeadSlot = currentHeadSlot;
    if (typeof ctx.onBeginHeadRebuild === 'function') {
      ctx.onBeginHeadRebuild();
    } else if (ctx.sculptController && typeof ctx.sculptController.beginHeadRebuild === 'function') {
      ctx.sculptController.beginHeadRebuild();
    }
  }

  function invokeFinalizeHeadGeometry() {
    if (typeof ctx.onFinalizeHeadGeometry === 'function') {
      ctx.onFinalizeHeadGeometry();
    } else if (ctx.sculptController && typeof ctx.sculptController.finalizeHeadGeometry === 'function') {
      ctx.sculptController.finalizeHeadGeometry();
    }
  }

  function updateHudStatus(bodySpec) {
    var scaffoldingSlots = [];
    for (var i = 0; i < SCAFFOLDING_SLOT_ORDER.length; i++) {
      var entry = mountedSlots.get(SCAFFOLDING_SLOT_ORDER[i]);
      if (entry && entry.specKey && entry.scaffoldingLabel) {
        scaffoldingSlots.push(entry.scaffoldingLabel);
      }
    }

    var meshModeEl = document.getElementById('lbl-mesh-mode');
    if (meshModeEl) {
      meshModeEl.textContent = scaffoldingSlots.length > 0
        ? ('Authored Packs + ' + scaffoldingSlots.length + ' Scaffolding')
        : ('Authored GLB Packs • 36-Bone Rig');
    }

    var scaffBanner = document.getElementById('af-scaffolding-banner');
    if (scaffBanner) {
      if (scaffoldingSlots.length > 0) {
        scaffBanner.classList.remove('hidden');
        scaffBanner.textContent = '⚠️ Preview Scaffolding active (unauthored blockout): ' + scaffoldingSlots.join(', ');
      } else {
        scaffBanner.classList.add('hidden');
        scaffBanner.textContent = '';
      }
    }

    var statusEl = document.getElementById('status-text');
    if (statusEl && bodySpec) {
      var authoredCount = ctx.getAvatarMeshes().filter(function (m) { return m.metadata && m.metadata.authoredPack; }).length;
      statusEl.textContent = '36-Bone Authored Rig Ready — ' + bodySpec.id + ' + neutral_base_head_v5 (' + authoredCount + ' pack prims' +
        (scaffoldingSlots.length ? ', ' + scaffoldingSlots.length + ' preview scaffolding' : '') + ')';
    }
  }

  async function syncAvatarSlots(slotNames, options) {
    if (!ctx) return;
    var opts = options || {};
    var force = !!opts.force;
    var state = ctx.state;

    // Enforce adult content gate before diffing
    if (!state.adultContentEnabled && isPartAdultOnly(state.equipped && state.equipped.pelvis)) {
      state.equipped.pelvis = 'pelvis_smooth';
      syncAdultGateUI();
    }

    var plan = computeDesiredSlotPlan();
    if (!plan.bodySpec) return;

    var targetSet = expandTargetSlots(slotNames);
    var asyncTasks = [];
    var syncChanged = false;
    var headReplaced = false;
    var bodyReloaded = false;

    // 1. Process synchronous unmounts, procedural scaffolding updates, and launch async authored imports
    for (var i = 0; i < SLOT_ORDER.length; i++) {
      var slotName = SLOT_ORDER[i];
      if (!targetSet.has(slotName)) continue;

      var desired = plan.slots[slotName];
      var mounted = mountedSlots.get(slotName);
      var hasPending = pendingSpecs.has(slotName);
      var pendingSpec = hasPending ? pendingSpecs.get(slotName) : undefined;
      var alive = isMountedSlotAlive(mounted);

      if (hasPending) {
        if (!force && pendingSpec === desired.specKey) {
          continue;
        }
        // In-flight import is for a different specKey; invalidate it below.
      } else if (!force && mounted && alive && mounted.specKey === desired.specKey) {
        continue;
      }

      // Unmount if desired specKey is null
      if (!desired.specKey) {
        nextSlotToken(slotName);
        pendingSpecs.delete(slotName);
        if (mounted && mounted.meshes && mounted.meshes.length > 0) {
          if (slotName === 'head' || slotName === 'scaff:head') {
            if (!headReplaced) {
              invokeBeginHeadRebuild();
              headReplaced = true;
            }
          }
          disposeMeshes(mounted.meshes);
          syncChanged = true;
        }
        mountedSlots.set(slotName, { specKey: null, meshes: [], scaffoldingLabel: null });
        continue;
      }

      // Procedural scaffolding slot (synchronous)
      if (desired.kind === 'scaffolding') {
        nextSlotToken(slotName);
        pendingSpecs.delete(slotName);
        if (slotName === 'scaff:head' && !headReplaced) {
          invokeBeginHeadRebuild();
          headReplaced = true;
        }
        if (mounted && mounted.meshes && mounted.meshes.length > 0) {
          disposeMeshes(mounted.meshes);
        }
        var scaffMeshes = buildScaffoldingSlotMeshes(slotName, desired);
        mountedSlots.set(slotName, {
          specKey: desired.specKey,
          meshes: scaffMeshes,
          scaffoldingLabel: desired.hudLabel || null
        });
        syncChanged = true;
        continue;
      }

      // Authored GLB slot (asynchronous, guarded by per-slot generation token)
      (function (sName, sDesired) {
        var mySlotToken = nextSlotToken(sName);
        pendingSpecs.set(sName, sDesired.specKey);
        var isStale = function () { return slotTokens.get(sName) !== mySlotToken; };
        var packPromises = sDesired.packs.map(function (p) {
          return importPackMeshes(p.relPath, p.category, p.filterFn, isStale);
        });
        var substratePromise = (sName === 'body' && sDesired.bodySpec)
          ? fetchSubstratePack(sDesired.bodySpec)
          : Promise.resolve(null);
        asyncTasks.push(Promise.all([Promise.all(packPromises), substratePromise]).then(function (resolved) {
          var groups = resolved[0];
          var loadedSubstrates = resolved[1];
          var flat = [];
          for (var g = 0; g < groups.length; g++) {
            for (var k = 0; k < groups[g].length; k++) {
              flat.push(groups[g][k]);
            }
          }
          if (isStale()) {
            disposeMeshes(flat);
            return { slotName: sName, committed: false };
          }
          if (sName === 'body') {
            for (var b = 0; b < flat.length; b++) {
              if (flat[b] && flat[b].metadata && flat[b].metadata.packCategory === 'body') {
                flat[b].metadata.substrates = loadedSubstrates;
              }
            }
          }
          pendingSpecs.delete(sName);
          if (sName === 'head' && !headReplaced) {
            invokeBeginHeadRebuild();
            headReplaced = true;
          }
          var prev = mountedSlots.get(sName);
          if (prev && prev.meshes && prev.meshes.length > 0) {
            disposeMeshes(prev.meshes);
          }
          mountedSlots.set(sName, {
            specKey: sDesired.specKey,
            meshes: flat,
            scaffoldingLabel: null
          });
          if (sName === 'body') bodyReloaded = true;
          return { slotName: sName, committed: true };
        }, function (err) {
          if (!isStale()) {
            pendingSpecs.delete(sName);
          }
          throw err;
        }));
      })(slotName, desired);
    }

    // If synchronous unmounts or scaffolding changes occurred and we also have async tasks,
    // reflect synchronous disposals immediately so avatarMeshGroup never holds disposed meshes.
    if (syncChanged && asyncTasks.length > 0) {
      assembleAvatarMeshes();
    }

    var asyncCommitted = false;
    if (asyncTasks.length > 0) {
      var results = await Promise.all(asyncTasks);
      for (var r = 0; r < results.length; r++) {
        if (results[r] && results[r].committed) {
          asyncCommitted = true;
        }
      }
    }

    // Sync Gen* rig nodes if requested with an active pelvic addon (even if specKey didn't trigger mesh changes)
    var pelvisRigUpdated = false;
    if (opts.updateRigPose && plan.pelvisActive && targetSet.has('scaff:pelvis')) {
      syncGenitalRigNodes();
      pelvisRigUpdated = true;
    }

    // Check whether body triangle mask needs recomputing on the live body mesh
    var bodyEntry = mountedSlots.get('body');
    var bodyMesh = (bodyEntry && bodyEntry.meshes && bodyEntry.meshes.length > 0) ? bodyEntry.meshes[0] : null;
    var maskChanged = !!(bodyMesh && !bodyMesh.isDisposed() && (bodyReloaded || plan.maskKey !== lastBodyMaskKey));
    if (maskChanged) {
      applyBodySlotTriangleMask(bodyMesh, plan.maskOpts);
      lastBodyMaskKey = plan.maskKey;
    }

    var coatSig = computeCoatColorSignature();
    var coatChanged = (lastCoatColorSig !== null && coatSig !== lastCoatColorSig);
    var anyGeometryChanged = syncChanged || asyncCommitted || maskChanged;

    if (!anyGeometryChanged && !coatChanged && !pelvisRigUpdated) {
      return;
    }

    if (syncChanged || asyncCommitted) {
      assembleAvatarMeshes();
    }

    // Apply live coupled morphs, head sculpt finalization (only if head changed), materials, heatmap & HUD counters
    applyLiveSliders();
    if (headReplaced) {
      invokeFinalizeHeadGeometry();
    }
    if (coatChanged) {
      applyLiveColors();
    } else if (typeof ctx.updateMaterialsFromState === 'function') {
      ctx.updateMaterialsFromState();
    }
    lastCoatColorSig = coatSig;

    if (typeof ctx.refreshSkinWeightHeatmapView === 'function') ctx.refreshSkinWeightHeatmapView();
    applyUnderlayerVisibility();
    if (ctx.shadowRig && typeof ctx.shadowRig.syncAvatarMeshes === 'function') {
      ctx.shadowRig.syncAvatarMeshes(ctx.getAvatarMeshes());
    }
    if (typeof ctx.updateBoneOverlayVisibility === 'function') ctx.updateBoneOverlayVisibility();
    if (typeof ctx.rebuildShellFur === 'function') {
      ctx.rebuildShellFur();
    }
    if (typeof ctx.updatePolyCounter === 'function') ctx.updatePolyCounter();

    updateHudStatus(plan.bodySpec);
    decoratePartCardsDom();
  }

  async function buildAvatar(options) {
    if (!ctx) return;
    return syncAvatarSlots(null, options);
  }

  function handleEquipPart(partId, targetSlotKey, origEquipFn) {
    if (!ctx) return;
    var part = ctx.PART_CATALOG.find(function (p) { return p.id === partId; });
    if (!part) return;

    // Gate adult-only pelvic modules behind explicit adult_content_enabled
    if (part.adultOnly && !ctx.state.adultContentEnabled) {
      syncAdultGateUI();
      if (typeof ctx.showToast === 'function') {
        ctx.showToast('🔒 Enable "18+ Adult Anatomy" in Proportions → Pelvic first');
      }
      var statusEl = document.getElementById('status-text');
      if (statusEl) {
        statusEl.textContent = '🔒 Adult module blocked — enable adult_content_enabled in Proportions tab first';
      }
      return;
    }

    if (part.isToggleAccessory) {
      ctx.state.accessories = ctx.state.accessories || {};
      ctx.state.accessories[part.slot] = !ctx.state.accessories[part.slot];
      syncAvatarSlots([part.slot]);
      decoratePartCardsDom();
      if (typeof ctx.showToast === 'function') {
        ctx.showToast((ctx.state.accessories[part.slot] ? '✨ Equipped ' : '➖ Removed ') + part.name);
      }
      return;
    }

    origEquipFn(partId, targetSlotKey);
  }

  function serializeEquippedParts() {
    if (!ctx) return [];
    var eq = ctx.state.equipped || {};
    var acc = ctx.state.accessories || {};
    var out = [];

    if (eq.head === 'head_protogen') {
      out.push({ slot: 'head', part: 'head_protogen' });
    }
    if (eq.ears === 'ears_dragon' || eq.ears === 'horns_curved_pair') {
      out.push({ slot: 'head.top', part: 'horns_curved_pair' });
    } else if (eq.ears === 'ears_protogen') {
      out.push({ slot: 'ears', part: 'ears_protogen' });
    } else if (eq.ears) {
      out.push({ slot: 'ear.L', part: 'ear_canine_upright' });
      out.push({ slot: 'ear.R', part: 'ear_canine_upright' });
    }

    if (eq.torso === 'torso_protogen') {
      out.push({ slot: 'torso', part: 'torso_protogen' });
    }

    if (eq.armL === 'arm_paw') {
      out.push({ slot: 'arm.L', part: 'paw_hand_l' });
    } else if (eq.armL && eq.armL !== 'arm_muscular') {
      out.push({ slot: 'armL', part: eq.armL });
    }
    if (eq.armR === 'arm_paw') {
      out.push({ slot: 'arm.R', part: 'paw_hand_r' });
    } else if (eq.armR && eq.armR !== 'arm_muscular') {
      out.push({ slot: 'armR', part: eq.armR });
    }

    if (eq.legL === 'leg_digitigrade') {
      out.push({ slot: 'leg.digi.L', part: 'legs_digitigrade_l' });
    } else if (eq.legL && eq.legL !== 'leg_plantigrade') {
      out.push({ slot: 'legL', part: eq.legL });
    }
    if (eq.legR === 'leg_digitigrade') {
      out.push({ slot: 'leg.digi.R', part: 'legs_digitigrade_r' });
    } else if (eq.legR && eq.legR !== 'leg_plantigrade') {
      out.push({ slot: 'legR', part: eq.legR });
    }

    if (eq.wings && eq.wings !== 'wing_none') {
      out.push({ slot: 'wings', part: eq.wings });
    }

    if (eq.tail === 'tail_fennec' || eq.tail === 'tail_wolf' || eq.tail === 'tail_leopard' || eq.tail === 'tail_canine_bushy') {
      out.push({ slot: 'tail.base', part: 'tail_canine_bushy' });
    } else if (eq.tail && eq.tail !== 'tail_none') {
      out.push({ slot: 'tail', part: eq.tail });
    }

    if (acc.cheekTufts) {
      out.push({ slot: 'hair', part: 'fur_cheek_tufts' });
    }
    if (acc.chestRuff) {
      out.push({ slot: 'neck.ruff', part: 'fur_chest_ruff' });
    }
    if (acc.earTufts && eq.ears !== 'ears_protogen') {
      out.push({ slot: 'ear.L', part: 'fur_ear_tufts' });
    }

    if (eq.pelvis && eq.pelvis !== 'pelvis_smooth') {
      if (!isPartAdultOnly(eq.pelvis) || ctx.state.adultContentEnabled) {
        out.push({ slot: 'pelvis', part: eq.pelvis });
      }
    }
    return out;
  }

  function restoreEquippedParts(record) {
    if (!ctx || !record) return;
    var identity = record.identity || {};
    if (typeof identity.adult_content_enabled === 'boolean') {
      ctx.state.adultContentEnabled = identity.adult_content_enabled;
    }
    if (identity.web_equipped && typeof identity.web_equipped === 'object') {
      Object.keys(identity.web_equipped).forEach(function (slot) {
        if (slot in ctx.state.equipped) {
          var pid = identity.web_equipped[slot];
          ctx.state.equipped[slot] = (!ctx.state.adultContentEnabled && isPartAdultOnly(pid)) ? 'pelvis_smooth' : pid;
        }
      });
    }
    if (identity.accessories && typeof identity.accessories === 'object') {
      ctx.state.accessories = {
        cheekTufts: !!identity.accessories.cheekTufts,
        chestRuff: !!identity.accessories.chestRuff,
        earTufts: !!identity.accessories.earTufts
      };
    }
    (record.parts || []).forEach(function (entry) {
      if (!entry || !entry.slot || !entry.part) return;
      var s = entry.slot, p = entry.part;
      if (s in ctx.state.equipped) {
        ctx.state.equipped[s] = (!ctx.state.adultContentEnabled && isPartAdultOnly(p)) ? 'pelvis_smooth' : p;
      } else if (p === 'horns_curved_pair') {
        ctx.state.equipped.ears = 'ears_dragon';
      } else if (p === 'ear_canine_upright' && ctx.state.equipped.ears === 'ears_protogen') {
        ctx.state.equipped.ears = 'ears_wolf';
      } else if (p === 'tail_canine_bushy') {
        if (['tail_fennec', 'tail_wolf', 'tail_leopard'].indexOf(ctx.state.equipped.tail) < 0) {
          ctx.state.equipped.tail = 'tail_wolf';
        }
      } else if (p === 'paw_hand_l') {
        ctx.state.equipped.armL = 'arm_paw';
      } else if (p === 'paw_hand_r') {
        ctx.state.equipped.armR = 'arm_paw';
      } else if (p === 'legs_digitigrade_l') {
        ctx.state.equipped.legL = 'leg_digitigrade';
      } else if (p === 'legs_digitigrade_r' || p === 'paw_foot_digi_r') {
        ctx.state.equipped.legR = 'leg_digitigrade';
      } else if (p === 'fur_cheek_tufts') {
        ctx.state.accessories = ctx.state.accessories || {};
        ctx.state.accessories.cheekTufts = true;
      } else if (p === 'fur_chest_ruff') {
        ctx.state.accessories = ctx.state.accessories || {};
        ctx.state.accessories.chestRuff = true;
      } else if (p === 'fur_ear_tufts') {
        ctx.state.accessories = ctx.state.accessories || {};
        ctx.state.accessories.earTufts = true;
      }
    });
  }

  function applySpeciesAccessories(speciesKey) {
    if (!ctx) return;
    var defaults = SPECIES_DEFAULT_TUFT_ACCESSORIES[speciesKey] || { cheekTufts: false, chestRuff: false, earTufts: false };
    ctx.state.accessories = {
      cheekTufts: !!defaults.cheekTufts,
      chestRuff: !!defaults.chestRuff,
      earTufts: !!defaults.earTufts
    };
  }

  function init(hostContext) {
    ctx = hostContext;
    mountedSlots.clear();
    slotTokens.clear();
    pendingSpecs.clear();
    lastBodyMaskKey = null;
    lastCoatColorSig = null;
    lastBuiltHeadSlot = null;
    ctx.state.adultContentEnabled = !!ctx.state.adultContentEnabled;
    ctx.state.bellyContactVariant = !!ctx.state.bellyContactVariant;
    ctx.state.showAnatomyUnderlayers = !!ctx.state.showAnatomyUnderlayers;
    if (!ctx.state.accessories) {
      applySpeciesAccessories(ctx.state.activeSpecies || 'fennec');
    }

    alignCanonicalRig();
    enrichCatalogAndTabs();
    injectStudioEnhancementPanels();
    syncCanonicalControlsFromState();
    initialized = true;
    return buildAvatar();
  }

  return {
    init: init,
    buildAvatar: buildAvatar,
    syncAvatarSlots: syncAvatarSlots,
    applyLiveSliders: applyLiveSliders,
    applyLiveColors: applyLiveColors,
    classifySubmeshAppearance: classifySubmeshAppearance,
    computeMeshCoatColors: computeMeshCoatColors,
    invalidateCoatBlendWeights: invalidateCoatBlendWeights,
    applyUnderlayerVisibility: applyUnderlayerVisibility,
    setAnatomyUnderlayersVisible: setAnatomyUnderlayersVisible,
    handleEquipPart: handleEquipPart,
    applySpeciesAccessories: applySpeciesAccessories,
    decoratePartCardsDom: decoratePartCardsDom,
    syncCanonicalControlsFromState: syncCanonicalControlsFromState,
    syncAdultGateUI: syncAdultGateUI,
    serializeEquippedParts: serializeEquippedParts,
    restoreEquippedParts: restoreEquippedParts,
    isPartAdultOnly: isPartAdultOnly,
    isPartAuthored: isPartAuthored,
    isPartMorphPreset: isPartMorphPreset,
    applyBodySlotTriangleMask: applyBodySlotTriangleMask,
    buildRawCanonicalSliderVector: buildRawCanonicalSliderVector,
    enrichCatalogAndTabs: enrichCatalogAndTabs,
    getLastCouplingEvaluation: function () { return lastCouplingEval; },
    getStats: function () {
      var meshes = ctx ? ctx.getAvatarMeshes() : [];
      var authored = meshes.filter(function (m) { return m.metadata && m.metadata.authoredPack; }).length;
      var scaffolding = meshes.filter(function (m) { return m.metadata && m.metadata.previewScaffolding; }).length;
      return {
        initialized: initialized,
        cachedPackCount: glbBufferCache.size,
        totalMeshes: meshes.length,
        authoredMeshes: authored,
        scaffoldingMeshes: scaffolding,
        liveSliderUpdates: liveSliderBuildCount
      };
    }
  };
}));
