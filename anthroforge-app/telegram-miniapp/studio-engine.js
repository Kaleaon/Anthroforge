/* Shared AnthroForge 3D Babylon.js studio engine.
 *
 * Used by both anthroforge-app/telegram-miniapp/index.html and
 * anthroforge-v2/anthroforge_3d_pro_v2.html as a classic IIFE script
 * (works over file://, repo-root HTTP serving, and static hosting without a bundler).
 * Studio-specific differences (characterName, extended debug hooks, deferred render loop,
 * on-demand Babylon GLTF plugins, touch scroll toggle, GLB sidecar export, and DOMContentLoaded
 * hooks) are passed explicitly via AFStudio.createStudio(options).
 */
(function (global) {
  'use strict';

  function createStudio(options) {
    const opts = options || {};
    const enableCharacterName = !!opts.enableCharacterName;
    const exposeExtendedDebugHooks = !!opts.exposeExtendedDebugHooks;
    const deferRenderLoopUntilLoad = !!opts.deferRenderLoopUntilLoad;
    const onDemandBabylonPlugins = !!opts.onDemandBabylonPlugins;
    const localOnlyBabylonPlugins = !!opts.localOnlyBabylonPlugins;
    const enableTouchScrollToggle = !!opts.enableTouchScrollToggle;
    const isMobile = !!opts.isMobile;
    const babylonPluginUrls = opts.babylonPluginUrls || {};

    // ============================================================================
    // 1. MODULAR PART CATALOG, RUTHANDROTH MAX BASE PROFILES & SPECIES DNA
    // ============================================================================
    const BASE_BODY_PROFILES = {
      max: {
        name: 'Neutral (Balanced Base)',
        shoulderWidth: 1.00, chestDepth: 0.98, pecMass: 0.25, waistTaper: 0.80,
        hipWidth: 0.98, gluteProjection: 0.30, thighMass: 0.98, calfMass: 0.95, armMass: 0.95
      },
      maxine: {
        name: 'Curvy (Sculpted Silhouette)',
        shoulderWidth: 0.92, chestDepth: 1.06, pecMass: 0.62, waistTaper: 0.66,
        hipWidth: 1.15, gluteProjection: 0.55, thighMass: 1.08, calfMass: 0.96, armMass: 0.86
      },
      maxwell: {
        name: 'Athletic (V-Taper Build)',
        shoulderWidth: 1.16, chestDepth: 1.08, pecMass: 0.45, waistTaper: 0.78,
        hipWidth: 0.94, gluteProjection: 0.34, thighMass: 1.08, calfMass: 1.06, armMass: 1.10
      },
      bara: {
        name: 'Heroic (Broad Muscular Build)',
        shoulderWidth: 1.32, chestDepth: 1.26, pecMass: 0.82, waistTaper: 0.86,
        hipWidth: 1.06, gluteProjection: 0.50, thighMass: 1.30, calfMass: 1.22, armMass: 1.34
      }
    };

    const PART_CATALOG = [
      // HEADS
      { id: 'head_fennec', slot: 'head', category: 'head', name: 'Fennec Vulpine Head', species: 'Fennec', badge: 'Organic Loft', desc: 'Continuous cranial-to-maxilla ribbon loft with cheek ruffs & canine fangs', icon: '🦊' },
      { id: 'head_wolf', slot: 'head', category: 'head', name: 'Arctic Lupine Head', species: 'Wolf', badge: 'Canid Skull', desc: 'Sculpted brow ridge, lupine stop transition, zygomatic ruff & articulated jaw', icon: '🐺' },
      { id: 'head_protogen', slot: 'head', category: 'head', name: 'Protogen LED Visor', species: 'Protogen', badge: 'Parabolic Visor', desc: 'Lofted parabolic nanite visor with glowing vector eye/mouth matrix', icon: '🤖' },
      { id: 'head_dragon', slot: 'head', category: 'head', name: 'Solar Draconic Head', species: 'Dragon', badge: 'Horned Snout', desc: 'Ridged reptilian maxilla with supraorbital crests & nasal horn', icon: '🐉' },
      { id: 'head_gryphon', slot: 'head', category: 'head', name: 'Aquila Gryphon Head', species: 'Gryphon', badge: 'Raptor Beak', desc: 'Curved aquiline raptor beak lofted seamlessly into feathered cranium', icon: '🦅' },
      { id: 'head_leopard', slot: 'head', category: 'head', name: 'Snow Felid Head', species: 'Leopard', badge: 'Feline Muzzle', desc: 'Broad mountain feline skull with compact snout & pronounced whisker pads', icon: '🐆' },

      // EARS & HORNS
      { id: 'ears_fennec', slot: 'ears', category: 'ears', name: 'Mega Fennec Sonar Ears', species: 'Fennec', badge: 'Concave Pinna', desc: 'Deeply cupped desert fox pinnae with inner antihelix & plush ear tufts', icon: '📡' },
      { id: 'ears_wolf', slot: 'ears', category: 'ears', name: 'Perked Lupine Ears', species: 'Wolf', badge: 'Cupped Canid', desc: 'Pointed concave lupine ears rigged for independent pitch & twitch', icon: '🔺' },
      { id: 'ears_dragon', slot: 'ears', category: 'ears', name: 'Swept Draconic Horns', species: 'Dragon', badge: 'Annulated', desc: 'Multi-ring swept royal dragon horns with corrugated keratin ridges', icon: '👑' },
      { id: 'ears_protogen', slot: 'ears', category: 'ears', name: 'Cyber Telemetry Ears', species: 'Protogen', badge: 'Dual Fin', desc: 'Swept biomechanical antennae ears with glowing telemetry channels', icon: '⚡' },
      { id: 'ears_gryphon', slot: 'ears', category: 'ears', name: 'Feathered Lynx Tufts', species: 'Gryphon', badge: 'Plumed', desc: 'Swept avian-feline ear plumes with layered tip feathers', icon: '🪶' },
      { id: 'ears_leopard', slot: 'ears', category: 'ears', name: 'Rounded Felid Ears', species: 'Leopard', badge: 'Cupped Feline', desc: 'Rounded concave mountain cat pinnae with dark dorsal tips', icon: '🐾' },

      // TORSOS
      { id: 'torso_lithe', slot: 'torso', category: 'torso', name: 'Lithe Vulpine Torso', species: 'Fennec', badge: 'Smooth Rigged', desc: 'Continuous pelvis-waist-ribcage-neck loft with sculpted collar ruff', icon: '🦺' },
      { id: 'torso_athletic', slot: 'torso', category: 'torso', name: 'Alpha Lupine Torso', species: 'Wolf', badge: 'Anatomical', desc: 'Sculpted pectorals, linea alba, latissimus V-taper & neck mane', icon: '🛡️' },
      { id: 'torso_protogen', slot: 'torso', category: 'torso', name: 'Cyber-Core Cuirass', species: 'Protogen', badge: 'Arc Core', desc: 'Contoured biomech thoracic armor with glowing sternum reactor', icon: '💠' },
      { id: 'torso_dragon', slot: 'torso', category: 'torso', name: 'Draconic Scaled Chest', species: 'Dragon', badge: 'Ventral Scutes', desc: 'Muscular draconic torso with overlapping ventral belly scutes', icon: '🔥' },
      { id: 'torso_gryphon', slot: 'torso', category: 'torso', name: 'Plumed Avian Chest', species: 'Gryphon', badge: 'Layered Plume', desc: 'Broad avian sternum with layered breast plumage', icon: '✨' },

      // ARMS
      { id: 'arm_paw', slot: 'arm', category: 'arms', name: 'Furred Clawed Paws', species: 'Fennec/Wolf', badge: '5-Digit Loft', desc: 'Deltoid-bicep-forearm loft with 4 articulated fingers, thumb & paw pads', icon: '🐾' },
      { id: 'arm_muscular', slot: 'arm', category: 'arms', name: 'Were-Beast Brawler Arms', species: 'Wolf/Leopard', badge: 'Heavy Peak', desc: 'Heavy bicep/tricep & brachioradialis loft with forearm fur fringe', icon: '💪' },
      { id: 'arm_cyber', slot: 'arm', category: 'arms', name: 'Articulated Servo Prosthetic', species: 'Protogen', badge: 'Mecha Joint', desc: 'Contoured carbon-glass prosthetic limbs with glowing plasma cuffs', icon: '🦾' },
      { id: 'arm_dragon', slot: 'arm', category: 'arms', name: 'Scaled Draconic Arms', species: 'Dragon', badge: 'Elbow Spur', desc: 'Reptilian muscular forelimbs with swept elbow spurs & curved talons', icon: '🦎' },
      { id: 'arm_gryphon', slot: 'arm', category: 'arms', name: 'Raptor Talon Forelimbs', species: 'Gryphon', badge: 'Feathered', desc: 'Feathered upper arms transitioning into scaled golden eagle talons', icon: '🦅' },

      // LEGS
      { id: 'leg_digitigrade', slot: 'leg', category: 'legs', name: 'Digitigrade Vulpine Legs', species: 'Fennec/Wolf', badge: 'S-Curve Hock', desc: 'True anatomical thigh, gastrocnemius calf, raised tarsal hock & 4-toe paw', icon: '🦵' },
      { id: 'leg_plantigrade', slot: 'leg', category: 'legs', name: 'Plantigrade Anthro Legs', species: 'Universal', badge: 'Biped Stance', desc: 'Balanced bipedal thigh-knee-calf loft with 4 clawed toes', icon: '🦶' },
      { id: 'leg_cyber', slot: 'leg', category: 'legs', name: 'Cyber Reverse-Joint Legs', species: 'Protogen', badge: 'Thruster Calf', desc: 'Contoured cybernetic thigh plates with neon hydraulic hock struts', icon: '🦿' },
      { id: 'leg_dragon', slot: 'leg', category: 'legs', name: 'Heavy Draconic Stompers', species: 'Dragon', badge: 'Armored Hock', desc: 'Massive scaled thighs with calcaneal heel spurs & heavy talons', icon: '🦖' },
      { id: 'leg_gryphon', slot: 'leg', category: 'legs', name: 'Avian Raptor Hindlegs', species: 'Gryphon', badge: 'Taloned', desc: 'Feathered femoral breeches over scaled golden raptor bird talons', icon: '⚡' },

      // WINGS
      { id: 'wing_none', slot: 'wings', category: 'wings', name: 'No Dorsal Wings', species: 'None', badge: 'Streamlined', desc: 'Clean dorsal latissimus & spine profile', icon: '🚫' },
      { id: 'wing_feathered', slot: 'wings', category: 'wings', name: 'Grand Feathered Wings', species: 'Gryphon', badge: 'Airfoil Plume', desc: 'Cambered airfoil wing arm with 10 layered primary & covert flight feathers', icon: '🪽' },
      { id: 'wing_dragon', slot: 'wings', category: 'wings', name: 'Draconic Membrane Wings', species: 'Dragon', badge: 'Patagium Web', desc: '4 curved phalangeal wing-fingers with continuous lofted patagium membrane', icon: '🦇' },
      { id: 'wing_holo', slot: 'wings', category: 'wings', name: 'Hard-Light Plasma Wings', species: 'Protogen', badge: 'Energy Pinion', desc: 'Arc-reactor dorsal pylons projecting tapered hard-light plasma blades', icon: '💠' },

      // TAILS
      { id: 'tail_fennec', slot: 'tail', category: 'tail', name: 'Lantern Plume Fox Tail', species: 'Fennec', badge: '18-Ring Loft', desc: 'Voluminous S-curve fox tail lofted with fur-tuft harmonics & countershaded tip', icon: '🦊' },
      { id: 'tail_wolf', slot: 'tail', category: 'tail', name: 'Lupine Brush Tail', species: 'Wolf', badge: 'Natural Sway', desc: 'Thick expressive lupine brush tail rigged across 3 caudal spine bones', icon: '🐺' },
      { id: 'tail_leopard', slot: 'tail', category: 'tail', name: 'Snow Leopard Rope Tail', species: 'Leopard', badge: 'Extra Long', desc: 'Long cylindrical counterbalance feline tail with thick rounded tip', icon: '🐆' },
      { id: 'tail_dragon', slot: 'tail', category: 'tail', name: 'Spiked Draconic Tail', species: 'Dragon', badge: 'Spade Tip', desc: 'Heavy tapering reptile tail with dorsal ridge chevrons & cordate spade tip', icon: '🐉' },
      { id: 'tail_cyber', slot: 'tail', category: 'tail', name: 'Segmented Mech Tail', species: 'Protogen', badge: 'Reactor Tip', desc: 'Articulated vertebral armor fairings with glowing plasma tip', icon: '🔌' },
      { id: 'tail_gryphon', slot: 'tail', category: 'tail', name: 'Avian Fan-Plume Tail', species: 'Gryphon', badge: 'Feather Fan', desc: '7-feather spread raptor tail fan with golden tip banding', icon: '🪶' },
      { id: 'tail_none', slot: 'tail', category: 'tail', name: 'No Tail', species: 'None', badge: 'Tailless', desc: 'Clean coccyx termination', icon: '🚫' },

      // PELVIC ANATOMY STYLES (6-Bone Pelvic Chain)
      { id: 'pelvis_smooth', slot: 'pelvis', category: 'pelvis', name: 'Smooth Pelvis', species: 'Universal', badge: 'SFW Default', desc: 'Clean anatomical pelvic contour with no external geometry', icon: '🛡️' },
      { id: 'pelvis_bulge', slot: 'pelvis', category: 'pelvis', adultOnly: true, name: 'Athletic Briefs Contour', species: 'Universal', badge: 'Contoured', desc: 'Contoured athletic briefs silhouette weighted to the pelvic chain', icon: '🩲' },
      { id: 'pelvis_canine', slot: 'pelvis', category: 'pelvis', adultOnly: true, name: 'Canid / Vulpine Sheath & Knot', species: 'Wolf/Fennec', badge: '6-Bone Chain', desc: 'Rigged across the 6-bone pelvic chain with fullness and curve sliders', icon: '🐺' },
      { id: 'pelvis_draconic', slot: 'pelvis', category: 'pelvis', adultOnly: true, name: 'Draconic Tapered Ridge', species: 'Dragon', badge: '6-Bone Chain', desc: 'Ribbed draconic anatomical loft rigged to the 6-bone pelvic chain', icon: '🐉' },
      { id: 'pelvis_equine', slot: 'pelvis', category: 'pelvis', adultOnly: true, name: 'Flared Medial Ring Style', species: 'Hybrid', badge: '6-Bone Chain', desc: 'Flared anatomical loft with medial ring and pitch/curve rigging', icon: '⚡' }
    ];

    const SPECIES_PRESETS = {
      fennec: {
        label: 'Fennec Fox Preset',
        baseBody: 'max',
        equipped: {
          head: 'head_fennec', ears: 'ears_fennec', torso: 'torso_lithe',
          armL: 'arm_paw', armR: 'arm_paw', legL: 'leg_digitigrade', legR: 'leg_digitigrade',
          wings: 'wing_none', tail: 'tail_fennec', pelvis: 'pelvis_smooth'
        },
        colors: { primary: '#e09f5a', secondary: '#fff3e0', accent: '#3b2314', glow: '#06b6d4', claws: '#d4af37', finish: 'fur' },
        morphs: { height: 0.95, torso: 0.94, shoulders: 0.95, muzzle: 0.95, ears: 1.42, limbs: 0.95, tail: 1.32, wings: 1.0 }
      },
      wolf: {
        label: 'Arctic Wolf Preset',
        baseBody: 'maxwell',
        equipped: {
          head: 'head_wolf', ears: 'ears_wolf', torso: 'torso_athletic',
          armL: 'arm_muscular', armR: 'arm_muscular', legL: 'leg_digitigrade', legR: 'leg_digitigrade',
          wings: 'wing_none', tail: 'tail_wolf', pelvis: 'pelvis_smooth'
        },
        colors: { primary: '#64748b', secondary: '#f1f5f9', accent: '#1e293b', glow: '#f59e0b', claws: '#cbd5e1', finish: 'fur' },
        morphs: { height: 1.05, torso: 1.10, shoulders: 1.14, muzzle: 1.10, ears: 1.02, limbs: 1.10, tail: 1.12, wings: 1.0 }
      },
      protogen: {
        label: 'Cyber-Protogen Preset',
        baseBody: 'maxwell',
        equipped: {
          head: 'head_protogen', ears: 'ears_protogen', torso: 'torso_protogen',
          armL: 'arm_cyber', armR: 'arm_cyber', legL: 'leg_cyber', legR: 'leg_cyber',
          wings: 'wing_holo', tail: 'tail_cyber', pelvis: 'pelvis_smooth'
        },
        colors: { primary: '#1e293b', secondary: '#e2e8f0', accent: '#0f172a', glow: '#00f2fe', claws: '#f59e0b', finish: 'cyber' },
        morphs: { height: 1.02, torso: 1.04, shoulders: 1.08, muzzle: 1.02, ears: 1.10, limbs: 1.06, tail: 1.15, wings: 1.10 }
      },
      dragon: {
        label: 'Solar Dragon Preset',
        baseBody: 'bara',
        equipped: {
          head: 'head_dragon', ears: 'ears_dragon', torso: 'torso_dragon',
          armL: 'arm_dragon', armR: 'arm_dragon', legL: 'leg_dragon', legR: 'leg_dragon',
          wings: 'wing_dragon', tail: 'tail_dragon', pelvis: 'pelvis_smooth'
        },
        colors: { primary: '#991b1b', secondary: '#fbbf24', accent: '#450a0a', glow: '#f97316', claws: '#fde047', finish: 'scales' },
        morphs: { height: 1.10, torso: 1.16, shoulders: 1.20, muzzle: 1.20, ears: 1.22, limbs: 1.16, tail: 1.28, wings: 1.22 }
      },
      gryphon: {
        label: 'Avian Gryphon Preset',
        baseBody: 'maxwell',
        equipped: {
          head: 'head_gryphon', ears: 'ears_gryphon', torso: 'torso_gryphon',
          armL: 'arm_gryphon', armR: 'arm_gryphon', legL: 'leg_gryphon', legR: 'leg_gryphon',
          wings: 'wing_feathered', tail: 'tail_gryphon', pelvis: 'pelvis_smooth'
        },
        colors: { primary: '#78350f', secondary: '#fef3c7', accent: '#1c1917', glow: '#38bdf8', claws: '#f59e0b', finish: 'sleek' },
        morphs: { height: 1.04, torso: 1.06, shoulders: 1.10, muzzle: 1.05, ears: 1.12, limbs: 1.04, tail: 1.14, wings: 1.28 }
      },
      leopard: {
        label: 'Snow Leopard Preset',
        baseBody: 'maxine',
        equipped: {
          head: 'head_leopard', ears: 'ears_leopard', torso: 'torso_athletic',
          armL: 'arm_paw', armR: 'arm_paw', legL: 'leg_digitigrade', legR: 'leg_digitigrade',
          wings: 'wing_none', tail: 'tail_leopard', pelvis: 'pelvis_smooth'
        },
        colors: { primary: '#cbd5e1', secondary: '#ffffff', accent: '#334155', glow: '#34d399', claws: '#e2e8f0', finish: 'fur' },
        morphs: { height: 1.00, torso: 1.02, shoulders: 1.02, muzzle: 0.88, ears: 0.88, limbs: 1.06, tail: 1.48, wings: 1.0 }
      }
    };

    const SOCKET_LABELS = [
      { key: 'head', label: 'Head' },
      { key: 'ears', label: 'Ears' },
      { key: 'torso', label: 'Torso' },
      { key: 'wings', label: 'Wings' },
      { key: 'armL', label: 'Arm L' },
      { key: 'armR', label: 'Arm R' },
      { key: 'legL', label: 'Leg L' },
      { key: 'legR', label: 'Leg R' },
      { key: 'tail', label: 'Tail' },
      { key: 'pelvis', label: 'Pelvis' }
    ];

    // ============================================================================
    // 2. APPLICATION STATE (INCLUDING BODYSLIDE .OSD & SOS/XPMSE SLIDERS)
    // ============================================================================
    const ADULT_PREF_STORAGE_KEY = 'anthroforge.adultContentEnabled';
    const GENITAL_BONE_NAMES = new Set(['GenBase', 'GenScrot', 'Gen01', 'Gen02', 'Gen03', 'Gen04']);

    function loadAdultContentPreference() {
      try {
        if (typeof localStorage !== 'undefined') {
          return localStorage.getItem(ADULT_PREF_STORAGE_KEY) === 'true';
        }
      } catch (_) {}
      return false;
    }

    function saveAdultContentPreference(enabled) {
      try {
        if (typeof localStorage !== 'undefined') {
          localStorage.setItem(ADULT_PREF_STORAGE_KEY, enabled ? 'true' : 'false');
        }
      } catch (_) {}
    }

    function isAdultPelvisPart(partId) {
      return typeof partId === 'string' && partId.length > 0 && partId !== 'pelvis_smooth';
    }

    function hasActiveAdultPelvis() {
      return !!(state.adultContentEnabled && isAdultPelvisPart(state.equipped && state.equipped.pelvis));
    }

    const state = {
      adultContentEnabled: loadAdultContentPreference(),
      activeSpecies: 'fennec',
      baseBody: 'max',
      highSubD: true,
      showWeightHeatmap: false,
      weightFalloffSigma: 1.45,
      activeCategory: 'all',
      symmetry: true,
      equipped: { ...SPECIES_PRESETS.fennec.equipped },
      colors: { ...SPECIES_PRESETS.fennec.colors },
      morphs: { ...SPECIES_PRESETS.fennec.morphs },
      headShape: { width: 1.0, height: 1.0, muzzleWidth: 1.0, muzzleHeight: 1.0, jawWidth: 1.0, cheek: 1.0, brow: 1.0 },
      headSculpt: {},
      sculptEnabled: false,
      sculptTool: 'clay_strips',
      sculptRadius: 0.10,
      sculptStrength: 0.35,
      sculptMaskErase: false,
      sculptUndo: [],
      bodyslide: {
        samson: 0,    // Muscular hypertrophy (.osd differential morph)
        samuel: 0,    // Powerbelly / core mass (.osd differential morph)
        samael: 0,    // Lean / waist taper (.osd differential morph)
        glutes: 25,   // Gluteal shelf & roundness (.osd differential morph)
        traps: 15,    // BBW_bulky_gray weremesh_1_shouldersfix beast trapezius hump
        meaner: 20    // BBW_bulky_gray weremesh3_head3_meaner brow scowl & fang snarl
      },
      sos: {
        length: 1.00, // Axial scale along Gen01-Gen04
        girth: 1.00,  // Radial thickness along Gen01-Gen04
        knot: 25,     // Base/Knot swell ratio (Gen01 vs Gen03)
        lift: 0,      // GenBase pitch angle (deg)
        curve: 12,    // Progressive upward curve across Gen02-Gen04 (deg)
        scrot: 1.00   // GenScrot scale
      },
      drivers: {
        jawOpen: 0,
        earPerk: 65,
        wingSpread: 70,
        tailCurl: 50
      },
      // Canonical Core sliders with no web counterpart (e.g. every
      // body.himbo.* slider from an imported preset). Kept as-is and
      // merged into the .afchar.json export; the web sliders above are
      // the only ones this UI edits directly. (Pass 2 vocabulary fix.)
      coreSliders: {},
      bodyPlan: 'plan.biped',
      legStyle: 'plantigrade',
      planParams: { 'plan.foreleg.length': 1.0, 'plan.hindleg.length': 1.0, 'serpent.length': 1.0, 'serpent.girth': 1.0 },
      planSliders: {},
      inventory: {},
      lighting: 'daylight',
      animMode: 'idle',
      animSpeed: 1.0,
      showSkeleton: false,
      wireframe: false,
      selectedBone: 'Chest',
      manualBoneOffsets: {},
      showGizmo: false,
      handPose: { fingerCurl: 0, thumbCurl: 0, spread: 0 },
      bindRootY: 0,
      legMetrics: null,
      draggedPartId: null,
      importedGlbMeshes: [],
      importedGlbName: '',
      externalOverlayMode: false
    };
    if (enableCharacterName) state.characterName = '';

    // ============================================================================
    // 3. BABYLON.JS SCENE, 54-HUMANOID + FURRY/SOS RIG & LINEAR BLEND SKINNING
    // ============================================================================
    let engine, scene, camera, glowLayer;
    let keyLight, rimLight, fillLight, hemiLight;
    let shadowRig = null;
    let stageRingMaterials = null;
    const shellFurManager = AFPBRStudio.createShellFurManager({ isMobile });
    const rigNodes = {};
    let avatarSkeleton = null;
    const avatarBones = {};
    const boneVisuals = [];
    let avatarMeshGroup = [];
    let socketDropIndicators = {};

    // Canonical 54-Humanoid + Furry / SoS Rig Contract (70 joints, zero 'bone_' prefixes)
    const BONE_HIERARCHY = AFAvatarPipeline.CANONICAL_BONE_HIERARCHY;

    const BONE_INDEX_MAP = {};
    BONE_HIERARCHY.forEach((b, idx) => { BONE_INDEX_MAP[b.name] = idx; });
    AFAvatarPipeline.attachLegacyAliases(BONE_INDEX_MAP);

    const FINGER_BONE_RE = /^(?:(Thumb|Index|Middle|Ring|Pinky)[123]_[LR]|(Left|Right)(Thumb|Index|Middle|Ring|Little)(Proximal|Intermediate|Distal))$/;

    function getMirrorBoneName(boneName) {
      if (boneName.endsWith('_L')) return boneName.slice(0, -2) + '_R';
      if (boneName.endsWith('_R')) return boneName.slice(0, -2) + '_L';
      if (boneName.startsWith('Left')) return 'Right' + boneName.slice(4);
      if (boneName.startsWith('Right')) return 'Left' + boneName.slice(5);
      return null;
    }

    function setBoneManualOffset(boneName, rx, ry, rz, applySymmetry = true) {
      const clampDeg = v => Math.max(-110, Math.min(110, Math.round(v * 10) / 10));
      const cRx = clampDeg(rx), cRy = clampDeg(ry), cRz = clampDeg(rz);
      const canon = AFAvatarPipeline.resolveCanonicalBoneName(boneName);
      if (state.manualBoneOffsets[canon]) {
        state.manualBoneOffsets[canon].rx = cRx;
        state.manualBoneOffsets[canon].ry = cRy;
        state.manualBoneOffsets[canon].rz = cRz;
      } else {
        state.manualBoneOffsets[canon] = { rx: cRx, ry: cRy, rz: cRz };
      }
      if (applySymmetry && state.symmetry) {
        const mirror = getMirrorBoneName(canon);
        if (mirror && state.manualBoneOffsets[mirror]) {
          state.manualBoneOffsets[mirror].rx = cRx;
          state.manualBoneOffsets[mirror].ry = -cRy;
          state.manualBoneOffsets[mirror].rz = -cRz;
        }
      }
    }

    const materials = {};

    let sculptController = null;
    let sculptControllerBabylon = null;
    let resizeBound = false;

    function createStudioSculptController(babylonRef) {
      sculptControllerBabylon = babylonRef || null;
      return AFSculpt.createStudioController({
        BABYLON: babylonRef || null,
        state,
        getScene: () => scene,
        getCamera: () => camera,
        getCanvas: () => document.getElementById('renderCanvas'),
        getMeshes: () => avatarMeshGroup,
        getRigNodes: () => rigNodes,
        boneHierarchy: BONE_HIERARCHY,
        onSelectBone: (boneName) => selectBoneInUI(boneName),
        onToast: (msg) => showToast(msg),
        onStrokeCommit: (label) => {
          if (window.AFHistoryManager) window.AFHistoryManager.commit(label || 'sculpt_stroke');
          else if (window.__AFHistory) {
            window.__AFHistory.record(label || 'Sculpt stroke');
            if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
          }
        }
      });
    }

    function ensureSculptController() {
      if (!sculptController) {
        sculptController = createStudioSculptController(typeof BABYLON !== 'undefined' ? BABYLON : null);
      }
      return sculptController;
    }

    function setViewportStatus(mode, text) {
      const dot = document.getElementById('status-dot');
      const statusEl = document.getElementById('status-text');
      const retryBtn = document.getElementById('btn-retry-3d');
      if (dot) {
        dot.classList.remove('status-dot-loading', 'status-dot-ready', 'status-dot-error', 'animate-pulse');
        if (mode === 'ready') {
          dot.classList.add('status-dot-ready', 'animate-pulse');
        } else if (mode === 'error') {
          dot.classList.add('status-dot-error');
        } else {
          dot.classList.add('status-dot-loading', 'animate-pulse');
        }
      }
      if (statusEl) {
        statusEl.classList.remove('text-amber-300', 'text-emerald-300', 'text-rose-300');
        statusEl.classList.add(mode === 'error' ? 'text-rose-300' : mode === 'ready' ? 'text-emerald-300' : 'text-amber-300');
        statusEl.textContent = text;
      }
      if (retryBtn) {
        retryBtn.classList.toggle('hidden', mode !== 'error');
      }
    }

    function initBabylon() {
      ensureSculptController();
      setViewportStatus('loading', 'Initializing 3D Viewport…');
      try {
        if (typeof BABYLON === 'undefined') {
          throw new Error('Babylon.js library failed to load');
        }
        if (engine && typeof engine.dispose === 'function') {
          try { engine.dispose(); } catch {}
        }
        engine = null;
        scene = null;
        studioLoaderReady = false;
        if (!sculptController || sculptControllerBabylon !== BABYLON) {
          sculptController = createStudioSculptController(BABYLON);
          const toolbarRoot = document.getElementById('sculpt-toolbar-root');
          if (toolbarRoot) sculptController.mountToolbar(toolbarRoot);
        }

        const canvas = document.getElementById('renderCanvas');
        engine = new BABYLON.Engine(canvas, true, { preserveDrawingBuffer: true, stencil: true });
        scene = new BABYLON.Scene(engine);
        scene.environmentTexture = AFPBRStudio.createStudioEnvironmentTexture(BABYLON, scene);
        scene.environmentIntensity = 0.68;

        camera = new BABYLON.ArcRotateCamera('cam', Math.PI / 2.22, Math.PI / 2.25, 3.65, new BABYLON.Vector3(0, 1.15, 0), scene);
        camera.attachControl(canvas, true);
        camera.minZ = 0.05;
        camera.lowerRadiusLimit = 0.45;
        camera.upperRadiusLimit = 8.5;
        camera.wheelPrecision = 42;
        camera.panningSensibility = 900;

        hemiLight = new BABYLON.HemisphericLight('hemi', new BABYLON.Vector3(0, 1, 0), scene);
        keyLight = new BABYLON.DirectionalLight('key', new BABYLON.Vector3(-0.55, -0.75, -0.45), scene);
        keyLight.position = new BABYLON.Vector3(4, 6, 4);
        if (shadowRig && typeof shadowRig.dispose === 'function') {
          shadowRig.dispose();
        }
        shadowRig = AFPBRStudio.createShadowRig(BABYLON, keyLight, { isMobile });
        rimLight = new BABYLON.PointLight('rim', new BABYLON.Vector3(-2.6, 2.7, -2.6), scene);
        fillLight = new BABYLON.PointLight('fill', new BABYLON.Vector3(2.6, 1.3, 2.3), scene);

        glowLayer = new BABYLON.GlowLayer('glow', scene, { blurKernelSize: 32 });

        createStudioPlatform();
        initMaterials();
        AFPBRStudio.configureGlowLayer(glowLayer, materials, stageRingMaterials);
        applyLightingPreset(state.lighting || 'daylight');
        buildSkeletonHierarchy();
        createSocketHighlightRings();
        rebuildAvatarGeometry();

        sculptController.bindPointerHandlers();

        let startTime = performance.now();
        scene.registerBeforeRender(() => {
          const elapsed = (performance.now() - startTime) * 0.001 * state.animSpeed;
          updateRigAnimation(elapsed);
        });

        const startRenderLoop = () => {
          if (!engine) return;
          engine.runRenderLoop(() => {
            if (scene) scene.render();
          });
        };
        if (deferRenderLoopUntilLoad && document.readyState !== 'complete') {
          window.addEventListener('load', () => setTimeout(startRenderLoop, 0), { once: true });
        } else {
          startRenderLoop();
        }

        if (!resizeBound) {
          resizeBound = true;
          let resizeRafId = null;
          function scheduleEngineResize(immediate) {
            if (immediate) {
              if (resizeRafId !== null && typeof cancelAnimationFrame === 'function') {
                cancelAnimationFrame(resizeRafId);
                resizeRafId = null;
              }
              if (engine) engine.resize();
              return;
            }
            if (resizeRafId !== null) return;
            const schedule = typeof requestAnimationFrame === 'function' ? requestAnimationFrame : (fn) => setTimeout(fn, 16);
            resizeRafId = schedule(() => {
              resizeRafId = null;
              if (engine) engine.resize();
            });
          }
          window.__afScheduleResize = scheduleEngineResize;

          window.addEventListener('resize', scheduleEngineResize);
          window.addEventListener('orientationchange', scheduleEngineResize);
          const canvasHost = document.getElementById('canvas-container');
          if (typeof ResizeObserver !== 'undefined' && canvasHost) {
            const ro = new ResizeObserver(() => scheduleEngineResize());
            ro.observe(canvasHost);
          }
        }

        const activePreset = SPECIES_PRESETS[state.activeSpecies];
        setViewportStatus('ready', `36-Bone Rig Ready — ${activePreset ? activePreset.label : 'Fennec Fox Preset'}`);
      } catch (err) {
        if (engine && typeof engine.dispose === 'function') {
          try { engine.dispose(); } catch {}
        }
        engine = null;
        scene = null;
        console.error('initBabylon failed:', err);
        setViewportStatus('error', `3D Viewport Unavailable — ${(err && err.message) || err}`);
      }

      // v2 verification handle (console / automated checks)
      const debugHandle = {
        state, rigNodes, BONE_HIERARCHY, GENITAL_BONE_NAMES, materials, shellFur: shellFurManager, applyLightingPreset,
        sculpt: sculptController, AFSculpt,
        rebuildAvatarGeometry, applySpeciesPreset, importExternalGlbFile, clearImportedGlbPreview,
        isStudioAvatarVisible: () => {
          const primary = avatarMeshGroup.filter(m => !(m.metadata && m.metadata.underlayer));
          return primary.length > 0 && primary.every(m => m.isVisible !== false);
        },
        setAdultContentEnabled, hasActiveAdultPelvis, equipPart,
        clearExternalGlbModel, updateExternalModelVisibility,
        get shadowRig() { return shadowRig; },
        get shadowGenerator() { return shadowRig ? shadowRig.shadowGenerator : null; },
        get glowLayer() { return glowLayer; },
        get boneVisuals() { return boneVisuals; },
        get skeleton() { return avatarSkeleton; },
        get bones() { return avatarBones; },
        get meshes() { return avatarMeshGroup; },
        get camera() { return camera; },
        get scene() { return scene; }
      };
      if (window.__AFHistory) debugHandle.history = window.__AFHistory;
      if (window.__AFAutosave) debugHandle.autosave = window.__AFAutosave;
      if (window.__AFRecordHelper) debugHandle.recordHelper = window.__AFRecordHelper;
      if (exposeExtendedDebugHooks) {
        debugHandle.sculptHeadAt = sculptHeadAt;
        debugHandle.pushSculptUndo = pushSculptUndo;
        debugHandle.undoSculptStroke = undoSculptStroke;
      }
      window.__AF = debugHandle;
    }

    function applyLightingPreset(mode) {
      state.lighting = mode || 'daylight';
      if (!scene || typeof BABYLON === 'undefined') return;
      AFPBRStudio.applyLightingPreset(
        BABYLON,
        scene,
        { hemi: hemiLight, key: keyLight, rim: rimLight, fill: fillLight },
        glowLayer,
        stageRingMaterials,
        state.lighting
      );
    }

    function createStudioPlatform() {
      const platformMat = new BABYLON.PBRMaterial('platMat', scene);
      platformMat.albedoColor = new BABYLON.Color3(0.11, 0.13, 0.16);
      platformMat.metallic = 0.08;
      platformMat.roughness = 0.72;

      const disc = BABYLON.MeshBuilder.CreateCylinder('pedestal', { diameterTop: 2.3, diameterBottom: 2.5, height: 0.08, tessellation: 8 }, scene);
      disc.position.y = -0.04;
      disc.material = platformMat;
      disc.receiveShadows = true;
      disc.isPickable = false;

      const ringMat = new BABYLON.PBRMaterial('ringMat', scene);
      ringMat.albedoColor = new BABYLON.Color3(0.28, 0.30, 0.34);
      ringMat.emissiveColor = BABYLON.Color3.Black();
      ringMat.metallic = 0.2;
      ringMat.roughness = 0.55;

      const outerRing = BABYLON.MeshBuilder.CreateTorus('pedestalRing', { diameter: 2.32, thickness: 0.022, tessellation: 64 }, scene);
      outerRing.position.y = 0.005;
      outerRing.material = ringMat;
      outerRing.isPickable = false;

      const innerRingMat = new BABYLON.PBRMaterial('innerRingMat', scene);
      innerRingMat.albedoColor = new BABYLON.Color3(0.24, 0.26, 0.30);
      innerRingMat.emissiveColor = BABYLON.Color3.Black();
      innerRingMat.metallic = 0.2;
      innerRingMat.roughness = 0.55;

      const innerRing = BABYLON.MeshBuilder.CreateTorus('innerRing', { diameter: 1.55, thickness: 0.015, tessellation: 48 }, scene);
      innerRing.position.y = 0.006;
      innerRing.material = innerRingMat;
      innerRing.isPickable = false;

      stageRingMaterials = { outerRing: ringMat, innerRing: innerRingMat };
    }

    function initMaterials() {
      AFPBRStudio.initPBRMaterials(BABYLON, scene, materials);
      updateMaterialsFromState();
    }

    function updateMaterialsFromState() {
      if (!scene || typeof BABYLON === 'undefined' || !materials.primary) return;
      AFPBRStudio.updatePBRMaterialsFromState(BABYLON, materials, state);
    }

    let shellFurDirty = false;
    function rebuildShellFur() {
      shellFurDirty = false;
      if (!scene || typeof BABYLON === 'undefined') return;
      shellFurManager.sync(BABYLON, scene, avatarMeshGroup, state, materials, keyLight);
    }

    function buildSkeletonHierarchy() {
      BONE_HIERARCHY.forEach(def => {
        const node = new BABYLON.TransformNode(def.name, scene);
        if (def.parent && rigNodes[def.parent]) {
          node.parent = rigNodes[def.parent];
        }
        node.position = new BABYLON.Vector3(def.pos[0], def.pos[1], def.pos[2]);
        rigNodes[def.name] = node;
        state.manualBoneOffsets[def.name] = { rx: 0, ry: 0, rz: 0 };

        if (def.name !== 'Root') {
          const isFine = def.name.startsWith('Gen') || /(Thumb|Index|Middle|Ring|Little|Eye)/.test(def.name);
          const jointMarker = BABYLON.MeshBuilder.CreatePolyhedron('joint_' + def.name, {
            type: 1, size: isFine ? 0.010 : 0.024
          }, scene);
          jointMarker.parent = node;
          jointMarker.material = materials.boneJoint;
          jointMarker.renderingGroupId = 1;
          jointMarker.metadata = { boneName: def.name };
          boneVisuals.push(jointMarker);
        }
      });

      // === v2: REAL SKELETON — one BABYLON.Bone per canonical rig node ===
      avatarSkeleton = new BABYLON.Skeleton('anthroForgeSkeleton', 'anthroforge-skeleton-1', scene);
      BONE_HIERARCHY.forEach(def => {
        const node = rigNodes[def.name];
        const local = BABYLON.Matrix.Compose(node.scaling, BABYLON.Quaternion.Identity(), node.position);
        const bone = new BABYLON.Bone(def.name, avatarSkeleton, def.parent ? avatarBones[def.parent] : null, local, local.clone(), local.clone());
        bone.linkTransformNode(node);
        avatarBones[def.name] = bone;
      });
      AFAvatarPipeline.attachLegacyAliases(rigNodes);
      AFAvatarPipeline.attachLegacyAliases(avatarBones);
      AFAvatarPipeline.attachLegacyAliases(state.manualBoneOffsets);
    }

    function createSocketHighlightRings() {
      const socketMap = {
        head: 'Head',
        ears: 'Head',
        torso: 'Chest',
        arm: 'Elbow_L',
        leg: 'Knee_L',
        wings: 'Chest',
        tail: 'Tail_1',
        pelvis: 'GenBase'
      };
      const ringMat = new BABYLON.PBRMaterial('dropRingMat', scene);
      ringMat.albedoColor = new BABYLON.Color3(0.02, 0.88, 1.0);
      ringMat.emissiveColor = new BABYLON.Color3(0.02, 0.88, 1.0);
      ringMat.unlit = true;

      Object.keys(socketMap).forEach(slot => {
        const ring = BABYLON.MeshBuilder.CreateTorus('dropRing_' + slot, { diameter: 0.42, thickness: 0.02, tessellation: 32 }, scene);
        ring.parent = rigNodes[socketMap[slot]];
        ring.material = ringMat;
        ring.isVisible = false;
        ring.isPickable = false;
        ring.renderingGroupId = 1;
        socketDropIndicators[slot] = ring;
      });
    }

    // ============================================================================
    // 4. 4-BONE LINEAR BLEND SKINNING (MatricesIndicesKind & MatricesWeightsKind)
    // ============================================================================
    /**
     * Converts a scalar weight w in [0, 1] into Blender / Outfit Studio's classic
     * Blue (0.0) -> Cyan (0.25) -> Green (0.5) -> Yellow (0.75) -> Red (1.0) heatmap color.
     */
    function weightToHeatmapColor(w) {
      const clamped = Math.max(0, Math.min(1, w));
      if (clamped < 0.25) {
        const t = clamped / 0.25;
        return new BABYLON.Color3(0, t, 1);
      } else if (clamped < 0.5) {
        const t = (clamped - 0.25) / 0.25;
        return new BABYLON.Color3(0, 1, 1 - t);
      } else if (clamped < 0.75) {
        const t = (clamped - 0.5) / 0.25;
        return new BABYLON.Color3(t, 1, 0);
      } else {
        const t = (clamped - 0.75) / 0.25;
        return new BABYLON.Color3(1, 1 - t, 0);
      }
    }

    /**
     * Computes 4-Bone Linear Blend Skinning buffers (MatricesIndicesKind and MatricesWeightsKind)
     * for every vertex on `mesh` using Gaussian distance falloff to the bone hierarchy.
     */
    function computeMeshSkinWeights(mesh, primaryBoneName) {
      const positions = mesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
      if (!positions) return;

      const numVerts = positions.length / 3;
      const matricesIndices = new Float32Array(numVerts * 4);
      const matricesWeights = new Float32Array(numVerts * 4);

      // Compute world positions of all 32 bones in current bind configuration
      BONE_HIERARCHY.forEach(b => rigNodes[b.name].computeWorldMatrix(true));
      mesh.computeWorldMatrix(true);
      const meshWorldMat = mesh.getWorldMatrix();

      // Candidate bones: the mesh's host bone, its parent and
      // grandparent, and its direct children — the anatomical chain
      // only. Scoring all 35 bones let weights bleed across
      // disconnected parts (thighs pulling GenBase, a leg pulling
      // the opposite leg, ears pulling the head). Siblings and
      // other branches are never candidates; Root is never scored.
      const boneWorldPositions = BONE_HIERARCHY.map(b => ({
        name: b.name,
        idx: BONE_INDEX_MAP[b.name],
        pos: rigNodes[b.name].getAbsolutePosition()
      }));
      const parentOf = {};
      const childrenOf = {};
      BONE_HIERARCHY.forEach(b => {
        if (b.parent) {
          parentOf[b.name] = b.parent;
          (childrenOf[b.parent] = childrenOf[b.parent] || []).push(b.name);
        }
      });
      const canonPrimary = AFAvatarPipeline.resolveCanonicalBoneName(primaryBoneName);
      const candidateNames = new Set([canonPrimary]);
      let up = canonPrimary;
      for (let i = 0; i < 2 && parentOf[up]; i++) {
        up = parentOf[up];
        if (up !== 'Root') candidateNames.add(up);
      }
      (childrenOf[canonPrimary] || []).forEach(c => candidateNames.add(c));
      let candidateBones = boneWorldPositions.filter(bw => bw.idx !== 0 && candidateNames.has(bw.name));
      if (!hasActiveAdultPelvis()) {
        candidateBones = candidateBones.filter(bw => !GENITAL_BONE_NAMES.has(bw.name));
      }
      if (candidateBones.length === 0) {
        candidateBones = boneWorldPositions.slice(1).filter(bw => hasActiveAdultPelvis() || !GENITAL_BONE_NAMES.has(bw.name));
      }

      // Sigma is in world metres, and the whole bind pose scales with
      // state.morphs.height (Root scaling) — scale the falloff with
      // it so tall/short characters keep the same relative falloff.
      const heightScale = state.morphs && state.morphs.height > 0 ? state.morphs.height : 1;
      const isFingerChain = FINGER_BONE_RE.test(canonPrimary);
      const sigma = (isFingerChain ? 0.032 : 0.16) * state.weightFalloffSigma * heightScale;
      const twoSigmaSq = 2 * sigma * sigma;
      const primaryIdx = BONE_INDEX_MAP[canonPrimary] ?? 0;

      for (let v = 0; v < numVerts; v++) {
        const localPos = new BABYLON.Vector3(positions[v * 3], positions[v * 3 + 1], positions[v * 3 + 2]);
        const worldPos = BABYLON.Vector3.TransformCoordinates(localPos, meshWorldMat);

        // Score candidate bones only, by Gaussian kernel + primary
        // anatomical affinity boost
        const scores = [];
        for (const bw of candidateBones) {
          const dSq = BABYLON.Vector3.DistanceSquared(worldPos, bw.pos);
          let w = Math.exp(-dSq / twoSigmaSq);
          if (bw.idx === primaryIdx) w *= 1.85; // Anchor affinity to host anatomical socket
          scores.push({ idx: bw.idx, w });
        }

        scores.sort((a, b) => b.w - a.w);
        const top4 = scores.slice(0, 4);
        let sumW = 0;
        for (let k = 0; k < top4.length; k++) sumW += top4[k].w;
        if (sumW < 1e-6) {
          matricesIndices[v * 4] = primaryIdx;
          matricesWeights[v * 4] = 1.0;
        } else {
          for (let k = 0; k < 4; k++) {
            if (k < top4.length) {
              matricesIndices[v * 4 + k] = top4[k].idx;
              matricesWeights[v * 4 + k] = top4[k].w / sumW;
            } else {
              // Fewer than 4 candidates in this chain — pad with the
              // primary bone at zero weight (Babylon still wants 4 slots).
              matricesIndices[v * 4 + k] = primaryIdx;
              matricesWeights[v * 4 + k] = 0;
            }
          }
        }
      }

      // Store official Babylon.js skinning buffers on the mesh
      mesh.setVerticesData(BABYLON.VertexBuffer.MatricesIndicesKind, matricesIndices, true);
      mesh.setVerticesData(BABYLON.VertexBuffer.MatricesWeightsKind, matricesWeights, true);
      mesh.metadata = mesh.metadata || {};
      mesh.metadata.matricesIndices = matricesIndices;
      mesh.metadata.matricesWeights = matricesWeights;
    }

    /**
     * Refresh vertex colors across all avatar meshes to show either:
     * - Normal organic Coat + Ventral Countershading colors, OR
     * - Live 4-Bone Linear Blend Skinning Weight Heatmap for `state.selectedBone`
     */
    function refreshSkinWeightHeatmapView(targetMeshes = avatarMeshGroup) {
      const targetBoneIdx = BONE_INDEX_MAP[state.selectedBone] ?? 0;
      let influencedVerts = 0;
      let maxWeightSeen = 0;

      if (state.showWeightHeatmap) {
        shellFurManager.disposeAll();
      }

      let exitedHeatmap = false;
      targetMeshes.forEach(mesh => {
        if (!mesh.metadata || !mesh.metadata.coatColors) return;
        if (!state.showWeightHeatmap) {
          if (!mesh.metadata.heatmapActive) return;
          exitedHeatmap = true;
          mesh.material = mesh.metadata.defaultMaterial || materials.organicSkin;
          sculptController.refreshMeshMaskColors(mesh);
          mesh.metadata.heatmapActive = false;
          return;
        }

        const mIndices = mesh.metadata.matricesIndices;
        const mWeights = mesh.metadata.matricesWeights;
        if (!mIndices || !mWeights) return;

        const numVerts = mIndices.length / 4;
        let heatColors = mesh.metadata.heatColors;
        if (!heatColors || heatColors.length !== numVerts * 4) {
          heatColors = new Float32Array(numVerts * 4);
          mesh.metadata.heatColors = heatColors;
        }

        for (let v = 0; v < numVerts; v++) {
          let wForSelectedBone = 0;
          for (let k = 0; k < 4; k++) {
            if (mIndices[v * 4 + k] === targetBoneIdx) {
              wForSelectedBone += mWeights[v * 4 + k];
            }
          }
          if (wForSelectedBone > 0.02) {
            influencedVerts++;
            if (wForSelectedBone > maxWeightSeen) maxWeightSeen = wForSelectedBone;
          }
          const hc = weightToHeatmapColor(wForSelectedBone);
          heatColors[v * 4] = hc.r;
          heatColors[v * 4 + 1] = hc.g;
          heatColors[v * 4 + 2] = hc.b;
          heatColors[v * 4 + 3] = 1.0;
        }

        const hasColorBuf = typeof mesh.isVerticesDataPresent === 'function'
          ? mesh.isVerticesDataPresent(BABYLON.VertexBuffer.ColorKind)
          : !!mesh.getVerticesData(BABYLON.VertexBuffer.ColorKind);
        if (hasColorBuf && typeof mesh.updateVerticesData === 'function') {
          mesh.updateVerticesData(BABYLON.VertexBuffer.ColorKind, heatColors, true);
        } else {
          mesh.setVerticesData(BABYLON.VertexBuffer.ColorKind, heatColors, true);
        }
        mesh.material = materials.weightHeatmap;
        mesh.metadata.heatmapActive = true;
      });

      if (exitedHeatmap && !state.showWeightHeatmap) {
        rebuildShellFur();
      }

      const statsEl = document.getElementById('lbl-bone-weight-stats');
      if (statsEl) {
        statsEl.textContent = `Bone [${state.selectedBone}]: ${influencedVerts.toLocaleString()} verts weighted (Peak w=${maxWeightSeen.toFixed(2)})`;
      }
      const bannerBoneEl = document.getElementById('lbl-weight-bone');
      if (bannerBoneEl) {
        bannerBoneEl.textContent = state.selectedBone;
      }
    }

    function updateAvatarCoatColorsFromState() {
      if (!scene || typeof BABYLON === 'undefined') return;
      avatarMeshGroup.forEach(mesh => {
        if (!mesh.metadata) return;
        if (mesh.metadata.coatBlendWeights) {
          AFSculpt.updateLoftCoatColors(BABYLON, mesh, state.colors, {
            skipVertexUpload: state.showWeightHeatmap
          });
          if (!state.showWeightHeatmap && mesh.metadata.sculptCache && mesh.metadata.sculptCache.sculptMask) {
            const mask = mesh.metadata.sculptCache.sculptMask;
            for (let i = 0; i < mask.length; i++) {
              if (mask[i] > 1e-4) {
                sculptController.refreshMeshMaskColors(mesh);
                break;
              }
            }
          }
        } else if (mesh.metadata.coatColors && mesh.metadata.defaultMaterial && (mesh.metadata.defaultMaterial.albedoColor || mesh.metadata.defaultMaterial.diffuseColor)) {
          const baseCol = mesh.metadata.defaultMaterial.albedoColor || mesh.metadata.defaultMaterial.diffuseColor;
          const cols = mesh.metadata.coatColors;
          for (let i = 0; i < cols.length; i += 4) {
            cols[i] = baseCol.r;
            cols[i + 1] = baseCol.g;
            cols[i + 2] = baseCol.b;
            cols[i + 3] = 1.0;
          }
        }
      });
    }

    function pushSculptUndo(mesh) {
      sculptController.pushUndo(mesh);
    }

    function sculptHeadAt(pick, extraOptions) {
      return sculptController.applyBrushTick(pick, extraOptions);
    }

    function undoSculptStroke() {
      sculptController.undoStroke();
    }

    function inferSlotFromBoneName(boneName) {
      if (!boneName) return 'torso';
      if (boneName === 'Head' || boneName === 'Jaw') return 'head';
      if (boneName === 'Ear_L' || boneName === 'Ear_R') return 'ears';
      if (boneName.startsWith('Gen')) return 'pelvis';
      if (boneName === 'Shoulder_L' || boneName === 'Elbow_L' || boneName === 'Wrist_L') return 'armL';
      if (boneName === 'Shoulder_R' || boneName === 'Elbow_R' || boneName === 'Wrist_R') return 'armR';
      if (FINGER_BONE_RE.test(boneName)) return boneName.endsWith('_R') || boneName.startsWith('Right') ? 'armR' : 'armL';
      if (boneName === 'Hip_L' || boneName === 'Knee_L' || boneName === 'Ankle_L' || boneName === 'Foot_L') return 'legL';
      if (boneName === 'Hip_R' || boneName === 'Knee_R' || boneName === 'Ankle_R' || boneName === 'Foot_R') return 'legR';
      if (boneName.startsWith('Wing_')) return 'wings';
      if (boneName.startsWith('Tail_')) return 'tail';
      return 'torso';
    }

    function stripDegenerateTriangles(mesh) {
      const pos = mesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
      const idx = mesh.getIndices();
      if (!pos || !idx || idx.length < 3) return;
      const clean = [];
      for (let t = 0; t + 2 < idx.length; t += 3) {
        const i0 = idx[t], i1 = idx[t + 1], i2 = idx[t + 2];
        if (i0 === i1 || i1 === i2 || i2 === i0) continue;
        const p0 = i0 * 3, p1 = i1 * 3, p2 = i2 * 3;
        const e1x = pos[p1] - pos[p0], e1y = pos[p1 + 1] - pos[p0 + 1], e1z = pos[p1 + 2] - pos[p0 + 2];
        const e2x = pos[p2] - pos[p0], e2y = pos[p2 + 1] - pos[p0 + 1], e2z = pos[p2 + 2] - pos[p0 + 2];
        const cx = e1y * e2z - e1z * e2y;
        const cy = e1z * e2x - e1x * e2z;
        const cz = e1x * e2y - e1y * e2x;
        const area2 = cx * cx + cy * cy + cz * cz;
        if (!Number.isFinite(area2) || area2 <= 1e-24) continue;
        clean.push(i0, i1, i2);
      }
      if (clean.length !== idx.length && clean.length >= 3) {
        mesh.setIndices(clean);
      }
    }

    function attachPartMesh(mesh, boneName, mat, slot = null) {
      // === v2: bake the bind-pose world transform into the vertices, unparent,
      // and bind the mesh to the real Skeleton (below, after weights are computed).
      mesh.parent = rigNodes[boneName];
      mesh.computeWorldMatrix(true);
      const bindWorld = mesh.getWorldMatrix().clone();
      const preBakeInfo = (mesh.metadata && mesh.metadata.eyeSpec)
        ? { ...mesh.metadata.eyeSpec, worldCenter: bindWorld.getTranslation().clone() }
        : null;
      mesh.parent = null;
      mesh.bakeTransformIntoVertices(bindWorld);
      stripDegenerateTriangles(mesh);
      mesh.position.setAll(0);
      mesh.rotation.setAll(0);
      mesh.scaling.setAll(1);
      const chosenMat = mat || materials.organicSkin;
      mesh.material = chosenMat;
      mesh.metadata = mesh.metadata || {};
      mesh.metadata.boneName = boneName;
      mesh.metadata.slot = slot || inferSlotFromBoneName(boneName);
      mesh.metadata.defaultMaterial = chosenMat;
      mesh.metadata.heatmapActive = false;
      sculptController.registerPartOnAttach(mesh, boneName, preBakeInfo);

      // Ensure every mesh has a Coat Color buffer so Heatmap Mode & Mask Preview toggle cleanly
      if (!mesh.metadata.coatColors) {
        const pos = mesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
        if (pos) {
          const count = pos.length / 3;
          const fallbackCols = new Float32Array(count * 4);
          const baseCol = chosenMat.albedoColor || chosenMat.diffuseColor || new BABYLON.Color3(0.9, 0.7, 0.5);
          for (let i = 0; i < count; i++) {
            fallbackCols[i * 4] = baseCol.r;
            fallbackCols[i * 4 + 1] = baseCol.g;
            fallbackCols[i * 4 + 2] = baseCol.b;
            fallbackCols[i * 4 + 3] = 1.0;
          }
          mesh.metadata.coatColors = fallbackCols;
        }
      }

      computeMeshSkinWeights(mesh, boneName);
      if (avatarSkeleton) {
        mesh.skeleton = avatarSkeleton;
        mesh.numBoneInfluencers = 4;
      }
      if (shadowRig) {
        shadowRig.registerCaster(mesh, true);
      }
      avatarMeshGroup.push(mesh);
      return mesh;
    }

    // ============================================================================
    // 5. SHARED STATIC WEB-PACK LOADER BRIDGE (studio-loader.js + couplings.js + AFSculpt)
    // ============================================================================
    function createOrganicLoftMesh(name, rings, boneName, options = {}) {
      const smoothPasses = state.highSubD ? (options.smoothPasses ?? 2) : 0;
      const mesh = AFSculpt.createWeldedLoftMesh(BABYLON, scene, name, rings, state.colors, {
        ...options,
        smoothPasses
      });
      return attachPartMesh(mesh, boneName, options.material || materials.organicSkin);
    }

    let studioLoaderReady = false;

    function ensureStudioLoaderInit() {
      if (studioLoaderReady || !window.AFStudioLoader || !scene) return;
      studioLoaderReady = true;
      const loaderOpts = {
        state,
        scene,
        camera,
        materials,
        rigNodes,
        avatarSkeleton,
        BONE_HIERARCHY,
        BASE_BODY_PROFILES,
        PART_CATALOG,
        sculptController,
        onBeginHeadRebuild: () => sculptController.beginHeadRebuild(),
        onFinalizeHeadGeometry: () => sculptController.finalizeHeadGeometry(),
        getAvatarMeshes: () => avatarMeshGroup,
        setAvatarMeshes: (next) => {
          avatarMeshGroup = next;
          if (state.importedGlbMeshes.length > 0) {
            setStudioAvatarVisible(false);
          }
        },
        attachPartMesh,
        refreshSkeletonBindPose,
        updateMaterialsFromState,
        refreshSkinWeightHeatmapView,
        updateBoneOverlayVisibility,
        rebuildShellFur,
        updatePolyCounter,
        renderSocketDropzones,
        rebuildShellFur,
        shadowRig,
        showToast
      };
      if (onDemandBabylonPlugins) {
        loaderOpts.ensureBabylonPlugin = ensureBabylonPlugin;
      }
      window.AFStudioLoader.init(loaderOpts);
    }

    // ============================================================================
    // 6. ANATOMICAL SPECIES, BODYSLIDE (.OSD) & SOS 6-BONE PART BUILDERS
    // ============================================================================
    const avatarUpdateScheduler = {
      rafId: null,
      materials: false,
      coatColors: false,
      allColors: false,
      rigPose: false,
      skinWeights: false,
      fullRebuild: false,
      slots: new Set(),
      colors: new Set()
    };

    function clearPendingAvatarUpdates() {
      if (avatarUpdateScheduler.rafId !== null) {
        if (typeof cancelAnimationFrame === 'function') {
          cancelAnimationFrame(avatarUpdateScheduler.rafId);
        }
        avatarUpdateScheduler.rafId = null;
      }
      avatarUpdateScheduler.materials = false;
      avatarUpdateScheduler.coatColors = false;
      avatarUpdateScheduler.allColors = false;
      avatarUpdateScheduler.rigPose = false;
      avatarUpdateScheduler.skinWeights = false;
      avatarUpdateScheduler.fullRebuild = false;
      avatarUpdateScheduler.slots.clear();
      avatarUpdateScheduler.colors.clear();
    }

    function hasPendingAvatarUpdates() {
      return avatarUpdateScheduler.fullRebuild ||
        avatarUpdateScheduler.materials ||
        avatarUpdateScheduler.coatColors ||
        avatarUpdateScheduler.rigPose ||
        avatarUpdateScheduler.skinWeights ||
        avatarUpdateScheduler.slots.size > 0 ||
        avatarUpdateScheduler.colors.size > 0;
    }

    function scheduleAvatarUpdate(opts = {}) {
      if (opts.fullRebuild) avatarUpdateScheduler.fullRebuild = true;
      if (opts.materials) avatarUpdateScheduler.materials = true;
      if (opts.coatColors) {
        avatarUpdateScheduler.coatColors = true;
        if (!opts.colors) avatarUpdateScheduler.allColors = true;
      }
      if (opts.rigPose) avatarUpdateScheduler.rigPose = true;
      if (opts.skinWeights) avatarUpdateScheduler.skinWeights = true;
      if (opts.slots) {
        for (const s of opts.slots) avatarUpdateScheduler.slots.add(s);
      }
      if (opts.colors) {
        for (const c of opts.colors) avatarUpdateScheduler.colors.add(c);
      }
      if (!hasPendingAvatarUpdates()) return;
      if (avatarUpdateScheduler.rafId === null) {
        if (typeof requestAnimationFrame === 'function') {
          avatarUpdateScheduler.rafId = requestAnimationFrame(() => {
            avatarUpdateScheduler.rafId = null;
            flushPendingAvatarUpdates();
          });
        } else {
          flushPendingAvatarUpdates();
        }
      }
    }

    function flushPendingAvatarUpdates() {
      if (avatarUpdateScheduler.rafId !== null) {
        if (typeof cancelAnimationFrame === 'function') {
          cancelAnimationFrame(avatarUpdateScheduler.rafId);
        }
        avatarUpdateScheduler.rafId = null;
      }
      if (!hasPendingAvatarUpdates()) return;

      const doFull = avatarUpdateScheduler.fullRebuild;
      const doMaterials = avatarUpdateScheduler.materials;
      const doCoatColors = avatarUpdateScheduler.coatColors;
      const doAllColors = avatarUpdateScheduler.allColors;
      const doRigPose = avatarUpdateScheduler.rigPose;
      const doSkinWeights = avatarUpdateScheduler.skinWeights;
      const dirtySlots = Array.from(avatarUpdateScheduler.slots);
      const dirtyColors = Array.from(avatarUpdateScheduler.colors);
      avatarUpdateScheduler.fullRebuild = false;
      avatarUpdateScheduler.materials = false;
      avatarUpdateScheduler.coatColors = false;
      avatarUpdateScheduler.allColors = false;
      avatarUpdateScheduler.rigPose = false;
      avatarUpdateScheduler.skinWeights = false;
      avatarUpdateScheduler.slots.clear();
      avatarUpdateScheduler.colors.clear();

      if (!scene) return;
      if (doFull) {
        rebuildAvatarGeometry();
        return;
      }
      if (dirtySlots.length > 0 || doRigPose) {
        rebuildAvatarSlots(dirtySlots, { updateRigPose: doRigPose });
      }
      if (doMaterials) {
        updateMaterialsFromState();
      }
      if (doCoatColors || dirtyColors.length > 0) {
        const effectiveDirtyColors = (!doAllColors && dirtyColors.length > 0) ? dirtyColors : undefined;
        if (window.AFStudioLoader) {
          window.AFStudioLoader.applyLiveColors(effectiveDirtyColors, { skipMaterials: doMaterials });
        } else {
          const hasCoatKey = !effectiveDirtyColors ||
            effectiveDirtyColors.some(c => c === 'primary' || c === 'secondary' || c === 'accent');
          if (hasCoatKey) {
            updateAvatarCoatColorsFromState();
          }
        }
      }
      if (doSkinWeights) {
        avatarMeshGroup.forEach(m => {
          if (m.metadata && m.metadata.boneName && !m.metadata.authoredPack) {
            computeMeshSkinWeights(m, m.metadata.boneName);
          }
        });
        refreshSkinWeightHeatmapView();
      }
    }
    window.flushPendingAvatarUpdates = flushPendingAvatarUpdates;

    function rebuildAvatarSlots(slotNames, options = {}) {
      if (!scene || !window.AFStudioLoader) return;
      if (!studioLoaderReady) {
        ensureStudioLoaderInit();
        return;
      }
      if (typeof window.AFStudioLoader.syncAvatarSlots === 'function') {
        window.AFStudioLoader.syncAvatarSlots(slotNames, options);
      } else {
        window.AFStudioLoader.buildAvatar(slotNames, options);
      }
    }

    function rebuildAvatarGeometry(opts = {}) {
      clearPendingAvatarUpdates();
      if (!scene) return;
      shellFurManager.disposeAll();
      if (!window.AFStudioLoader) return;
      if (!studioLoaderReady) {
        ensureStudioLoaderInit();
        return;
      }
      window.AFStudioLoader.buildAvatar();
    }

    function updateFangVisibility() {
      const showFangs = (state.drivers && state.drivers.jawOpen > 5);
      avatarMeshGroup.forEach(m => {
        if (m && m.name && m.name.startsWith('lowerFang_')) {
          m.isVisible = showFangs;
        }
      });
    }

    // === v2: re-derive every Bone's bind + rest matrix from the rig nodes'
    // current (bind-pose) local transforms, so morph-driven joint moves made
    // during rebuild become the new bind pose for skinning and export.
    function refreshSkeletonBindPose() {
      if (!avatarSkeleton) return;
      BONE_HIERARCHY.forEach(def => {
        const node = rigNodes[def.name];
        const bone = avatarBones[def.name];
        if (!node || !bone) return;
        const local = BABYLON.Matrix.Compose(node.scaling, BABYLON.Quaternion.Identity(), node.position);
        bone.updateMatrix(local);
        bone.setRestMatrix(local);
      });
      sculptController.captureBindPoseMatrices();
    }

    function updatePolyCounter() {
      let totalVerts = 0;
      avatarMeshGroup.forEach(m => {
        totalVerts += m.getTotalVertices();
      });
      state.importedGlbMeshes.forEach(m => {
        if (m.getTotalVertices) totalVerts += m.getTotalVertices();
      });
      const el = document.getElementById('poly-counter');
      if (el) {
        const activeBoneCount = hasActiveAdultPelvis()
          ? BONE_HIERARCHY.length
          : (BONE_HIERARCHY.length - GENITAL_BONE_NAMES.size);
        el.textContent = `${activeBoneCount} Bones • ${(totalVerts / 1000).toFixed(1)}k Verts • Skinned`;
      }
    }

    function updateBoneOverlayVisibility() {
      const showAdultBones = !!state.adultContentEnabled;
      const hasWings = state.equipped.wings && state.equipped.wings !== 'wing_none';
      const showProcedural = state.importedGlbMeshes.length === 0 || state.externalOverlayMode;
      boneVisuals.forEach(v => {
        const boneName = v.metadata && v.metadata.boneName;
        const isGenBone = !!(boneName && GENITAL_BONE_NAMES.has(boneName));
        const isWingJoint = v.name && v.name.startsWith('joint_Wing_');
        v.isVisible = state.showSkeleton && showProcedural && (!isGenBone || showAdultBones) && (!isWingJoint || hasWings);
        if (boneName === state.selectedBone) {
          v.scaling.setAll(1.65);
        } else {
          v.scaling.setAll(1.0);
        }
      });
    }

    function updateExternalModelVisibility() {
      const hasExternal = state.importedGlbMeshes.length > 0;
      const showProcedural = !hasExternal || state.externalOverlayMode;
      avatarMeshGroup.forEach(m => {
        const isUnderlayer = !!(m.metadata && m.metadata.underlayer);
        m.isVisible = isUnderlayer ? (showProcedural && !!state.showAnatomyUnderlayers) : showProcedural;
        m.isPickable = isUnderlayer ? false : showProcedural;
      });
      updateBoneOverlayVisibility();
      const bar = document.getElementById('external-model-bar');
      if (bar) bar.classList.toggle('hidden', !hasExternal);
      const clearBtn = document.getElementById('btn-clear-glb');
      if (clearBtn) clearBtn.classList.toggle('hidden', !hasExternal);
      const lbl = document.getElementById('lbl-external-model');
      if (lbl && hasExternal) lbl.textContent = `3D: ${(state.importedGlbName || 'External').slice(0, 18)}`;
      const ovBtn = document.getElementById('btn-toggle-external-overlay');
      if (ovBtn) ovBtn.textContent = `👁️ Overlay Avatar: ${state.externalOverlayMode ? 'ON' : 'OFF'}`;
    }

    function clearExternalGlbModel() {
      state.importedGlbMeshes.forEach(m => {
        try { if (m && typeof m.dispose === 'function') m.dispose(); } catch (e) {}
      });
      state.importedGlbMeshes = [];
      state.importedGlbName = '';
      state.externalOverlayMode = false;
      updateExternalModelVisibility();
      const meshMode = document.getElementById('lbl-mesh-mode');
      if (meshMode) meshMode.textContent = 'Real Skeleton • 4-Bone Skinning';
      const preset = SPECIES_PRESETS[state.activeSpecies];
      const statusEl = document.getElementById('status-text');
      if (statusEl) statusEl.textContent = `36-Bone Rig Ready — ${(preset && preset.label) || state.activeSpecies}`;
      updatePolyCounter();
      showToast('🧹 Cleared external 3D model — restored procedural avatar');
    }

    // ============================================================================
    // 6.5. ON-DEMAND BABYLON GLTF PLUGIN LOADER (LOADERS / SERIALIZERS)
    // ============================================================================
    const BABYLON_PLUGIN_SOURCES = {
      loaders: {
        cdn: 'https://cdn.jsdelivr.net/npm/babylonjs-loaders@7.31.2/babylonjs.loaders.min.js',
        local: babylonPluginUrls.loaders || 'lib/babylonjs.loaders.min.js',
        label: 'GLTF/GLB loader',
        isLoaded: () => {
          if (typeof BABYLON === 'undefined' || !BABYLON.SceneLoader) return false;
          if (typeof BABYLON.SceneLoader.IsPluginForExtensionAvailable === 'function') {
            return BABYLON.SceneLoader.IsPluginForExtensionAvailable('.glb');
          }
          return !!(BABYLON.GLTFFileLoader || (BABYLON.GLTF2 && BABYLON.GLTF2.GLTFLoader));
        }
      },
      serializers: {
        cdn: 'https://cdn.jsdelivr.net/npm/babylonjs-serializers@7.31.2/babylonjs.serializers.min.js',
        local: babylonPluginUrls.serializers || 'lib/babylonjs.serializers.min.js',
        label: 'GLTF/GLB serializer',
        isLoaded: () => typeof BABYLON !== 'undefined' &&
          (typeof BABYLON.STLExport !== 'undefined' || typeof BABYLON.GLTF2Export !== 'undefined')
      },
      print_stl: {
        local: babylonPluginUrls.print_stl || 'print_stl.js',
        label: 'Print-ready STL exporter',
        isLoaded: () => typeof AFPrintSTL !== 'undefined' && typeof AFPrintSTL.buildAvatarSTL === 'function'
      }
    };
    const babylonPluginPromises = {};

    function loadScriptUrl(src) {
      return new Promise((resolve, reject) => {
        const script = document.createElement('script');
        script.src = src;
        script.async = true;
        script.onload = () => resolve();
        script.onerror = () => {
          script.remove();
          reject(new Error(`Failed to load ${src}`));
        };
        document.head.appendChild(script);
      });
    }

    function ensureBabylonPlugin(pluginKey) {
      const cfg = BABYLON_PLUGIN_SOURCES[pluginKey];
      if (!cfg) return Promise.reject(new Error(`Unknown Babylon plugin: ${pluginKey}`));
      if (cfg.isLoaded()) return Promise.resolve();
      if (babylonPluginPromises[pluginKey]) return babylonPluginPromises[pluginKey];

      let candidates;
      if (localOnlyBabylonPlugins || !cfg.cdn) {
        candidates = [cfg.local];
      } else {
        const preferLocal = (typeof window !== 'undefined' && window.location && window.location.protocol === 'file:') ||
          (typeof document !== 'undefined' && typeof document.querySelector === 'function' &&
            !!document.querySelector('script[src^="lib/babylon.js"], script[src^="./lib/babylon.js"]'));
        candidates = preferLocal ? [cfg.local, cfg.cdn] : [cfg.cdn, cfg.local];
      }

      const promise = (async () => {
        let lastErr = null;
        for (const url of candidates) {
          try {
            await loadScriptUrl(url);
            if (cfg.isLoaded()) return;
            lastErr = new Error(`${cfg.label} loaded from ${url} but did not register`);
          } catch (err) {
            lastErr = err;
          }
        }
        throw lastErr || new Error(`Failed to load ${cfg.label}`);
      })().catch((err) => {
        delete babylonPluginPromises[pluginKey];
        throw err;
      });

      babylonPluginPromises[pluginKey] = promise;
      return promise;
    }
    if (onDemandBabylonPlugins && typeof window !== 'undefined') {
      window.ensureBabylonPlugin = ensureBabylonPlugin;
    }

    // ============================================================================
    // 7. EXTERNAL .GLB / .GLTF CUSTOM MODEL IMPORTER
    // ============================================================================
    function setStudioAvatarVisible(visible) {
      avatarMeshGroup.forEach(m => {
        const isUnderlayer = !!(m.metadata && m.metadata.underlayer);
        m.isVisible = isUnderlayer ? (visible && !!state.showAnatomyUnderlayers) : visible;
      });
    }

    function clearImportedGlbPreview() {
      clearExternalGlbModel();
    }

    async function importExternalGlbFile(file) {
      if (!file) return;
      if (typeof AFRecord !== 'undefined' && AFRecord.isCharacterFile(file) && typeof window.__AFImportCharacterFile === 'function') {
        window.__AFImportCharacterFile(file);
        return;
      }
      if (!scene || typeof BABYLON === 'undefined' || (!onDemandBabylonPlugins && !BABYLON.SceneLoader)) {
        showToast('⚠️ 3D viewport is unavailable — cannot import .GLB');
        return;
      }
      showToast(`📂 Loading ${file.name}...`);
      if (onDemandBabylonPlugins) {
        try {
          await ensureBabylonPlugin('loaders');
        } catch (err) {
          showToast(`⚠️ Failed to load GLB loader plugin: ${err.message || err}`);
          return;
        }
      }
      const url = URL.createObjectURL(file);
      const ext = file.name.toLowerCase().endsWith('.gltf') ? '.gltf' : (file.name.toLowerCase().endsWith('.obj') ? '.obj' : '.glb');

      BABYLON.SceneLoader.ImportMeshAsync('', '', url, scene, null, ext).then((result) => {
        state.importedGlbMeshes.forEach(m => {
          if (m && typeof m.dispose === 'function') m.dispose();
        });
        state.importedGlbMeshes = result.meshes || [];
        state.importedGlbMeshes.forEach(m => {
          if (m) m.metadata = Object.assign({}, m.metadata, { importedPreview: true });
        });
        state.importedGlbName = file.name;
        state.externalOverlayMode = false;

        let min = new BABYLON.Vector3(Infinity, Infinity, Infinity);
        let max = new BABYLON.Vector3(-Infinity, -Infinity, -Infinity);
        state.importedGlbMeshes.forEach(m => {
          if (m.getTotalVertices && m.getTotalVertices() > 0) {
            m.computeWorldMatrix(true);
            const b = m.getBoundingInfo().boundingBox;
            min = BABYLON.Vector3.Minimize(min, b.minimumWorld);
            max = BABYLON.Vector3.Maximize(max, b.maximumWorld);
          }
        });

        const height = Math.max(0.01, max.y - min.y);
        const targetScale = 1.82 / height;
        const rootMesh = state.importedGlbMeshes[0];
        if (rootMesh) {
          rootMesh.scaling.scaleInPlace(targetScale);
          rootMesh.position.y = -min.y * targetScale;
        }

        updateExternalModelVisibility();
        const modeLbl = document.getElementById('lbl-mesh-mode');
        if (modeLbl) modeLbl.textContent = `Preview: ${file.name.slice(0, 14)}`;
        const statusEl = document.getElementById('status-text');
        if (statusEl) statusEl.textContent = `Previewing external GLB: ${file.name} (${state.importedGlbMeshes.length} meshes; studio avatar hidden — click Clear .GLB to restore)`;
        updatePolyCounter();
        showToast(`✅ Previewing ${file.name} (studio meshes hidden; click Clear .GLB to restore)`);
        URL.revokeObjectURL(url);
      }).catch((err) => {
        console.error('[import-glb]', err);
        const statusEl = document.getElementById('status-text');
        if (statusEl) statusEl.textContent = `⚠️ Could not preview ${file.name}. Choose a valid .glb or .gltf file and try again.`;
        showToast(`⚠️ Could not load ${file.name} — choose a valid .glb or .gltf file`);
        URL.revokeObjectURL(url);
      });
    }

    // ============================================================================
    // 8. PROCEDURAL SKELETAL ANIMATION ENGINE + SOS/XPMSE BONE TRANSFORMS
    // ============================================================================

    // Route character files (.afchar.json / AF1- JSON) to the record
    // importer and everything else to the GLB importer. Ported from the
    // per-page inline handlers when the studio engine was extracted;
    // importExternalGlbFile itself also routes character files when
    // __AFImportCharacterFile is present.
    async function handleImportedFile(file) {
      if (!file) return;
      if (typeof AFRecord !== 'undefined' && AFRecord.isCharacterFile(file)) {
        if (typeof window.__AFImportCharacterFile === 'function') {
          await window.__AFImportCharacterFile(file);
          return;
        }
        if (typeof window.AFImportJsonFile === 'function') {
          try {
            await window.AFImportJsonFile(file);
          } catch (err) {
            showToast(`⛔ JSON import failed: ${err && err.message ? err.message : err}`);
          }
          return;
        }
      }
      importExternalGlbFile(file);
    }

    // Grounded 2-bone foot IK + stance presets + finger articulation +
    // rotation gizmo, ported from the per-page inline studio (#74).
    let gizmoUtilLayer = null;
    let rotationGizmo = null;
    let lastProcPose = {};

    function initRotationGizmo() {
      if (rotationGizmo || !scene || typeof BABYLON === 'undefined') return;
      if (typeof BABYLON.UtilityLayerRenderer === 'undefined' || typeof BABYLON.RotationGizmo === 'undefined') return;
      gizmoUtilLayer = new BABYLON.UtilityLayerRenderer(scene);
      rotationGizmo = new BABYLON.RotationGizmo(gizmoUtilLayer);
      rotationGizmo.updateGizmoRotationToMatchAttachedMesh = true;
      rotationGizmo.scaleRatio = 0.85;
      rotationGizmo.attachedNode = null;
      const syncFromGizmo = () => {
        const bname = state.selectedBone;
        const node = rigNodes[bname];
        if (!node) return;
        const euler = node.rotationQuaternion ? node.rotationQuaternion.toEulerAngles() : node.rotation;
        const rad2deg = 180 / Math.PI;
        const baseProc = lastProcPose[bname] || { x: 0, y: 0, z: 0 };
        const rx = (euler.x - baseProc.x) * rad2deg;
        const ry = (euler.y - baseProc.y) * rad2deg;
        const rz = (euler.z - baseProc.z) * rad2deg;
        node.rotationQuaternion = null;
        setBoneManualOffset(bname, rx, ry, rz, true);
        selectBoneInUI(bname);
        if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
      };
      [rotationGizmo.xGizmo, rotationGizmo.yGizmo, rotationGizmo.zGizmo].forEach(g => {
        if (g && g.dragBehavior) {
          g.dragBehavior.onDragObservable.add(syncFromGizmo);
          g.dragBehavior.onDragEndObservable.add(syncFromGizmo);
        }
      });
    }

    function updateRotationGizmoAttachment() {
      if (!rotationGizmo) return;
      rotationGizmo.attachedNode = (state.showGizmo && rigNodes[state.selectedBone]) ? rigNodes[state.selectedBone] : null;
    }

    function applyHandCurlSliders(presetMode = null) {
      if (!state.handPose) state.handPose = { fingerCurl: 0, thumbCurl: 0, spread: 0 };
      const sides = state.symmetry
        ? ['L', 'R']
        : ((state.selectedBone.endsWith('_R') || state.selectedBone.startsWith('Right')) ? ['R'] : ((state.selectedBone.endsWith('_L') || state.selectedBone.startsWith('Left')) ? ['L'] : ['L', 'R']));
      const fCurl = state.handPose.fingerCurl / 100;
      const tCurl = state.handPose.thumbCurl / 100;
      const spread = state.handPose.spread / 100;
      const digits = [
        { name: 'Index',  spreadSign:  1.0 },
        { name: 'Middle', spreadSign:  0.3 },
        { name: 'Ring',   spreadSign: -0.3 },
        { name: 'Pinky',  spreadSign: -1.0 }
      ];
      sides.forEach(side => {
        const s = side === 'L' ? 1 : -1;
        digits.forEach(d => {
          let c1 = fCurl * 65, c2 = fCurl * 75, c3 = fCurl * 60;
          if (presetMode === 'claw') {
            c1 = -12; c2 = 68; c3 = 72;
          } else if (presetMode === 'point' && d.name === 'Index') {
            c1 = 0; c2 = 0; c3 = 0;
          }
          const spX = d.spreadSign * spread * 18;
          setBoneManualOffset(d.name + '1_' + side, spX, 0, -s * c1, false);
          setBoneManualOffset(d.name + '2_' + side, 0, 0, -s * c2, false);
          setBoneManualOffset(d.name + '3_' + side, 0, 0, -s * c3, false);
        });
        setBoneManualOffset('Thumb1_' + side, tCurl * 28, -s * tCurl * 18, -s * tCurl * 24, false);
        setBoneManualOffset('Thumb2_' + side, tCurl * 16, 0, -s * tCurl * 38, false);
        setBoneManualOffset('Thumb3_' + side, tCurl * 10, 0, -s * tCurl * 42, false);
      });
      selectBoneInUI(state.selectedBone);
      if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
    }

    // Per-side leg metrics for 2-bone analytic IK, derived from the rig
    // nodes' current local positions (morph-adjusted by the loader) with
    // the canonical hierarchy as fallback. Sole offset uses the PR's
    // unmeasured fallback; the loader owns mesh-sole grounding.
    function computeLegMetrics() {
      const hS = state.morphs && state.morphs.height > 0 ? state.morphs.height : 1;
      const posOf = (name) => {
        const node = rigNodes[name];
        if (node && node.position) return node.position;
        const def = BONE_HIERARCHY.find(b => b.name === name);
        return def ? { x: def.pos[0], y: def.pos[1], z: def.pos[2] } : { x: 0, y: 0, z: 0 };
      };
      state.bindRootY = rigNodes['Root'] && rigNodes['Root'].position ? rigNodes['Root'].position.y : 0;
      const side = (sideKey) => {
        const hipPos = posOf('Hip_' + sideKey);
        const kneePos = posOf('Knee_' + sideKey);
        const anklePos = posOf('Ankle_' + sideKey);
        const footPos = posOf('Foot_' + sideKey);
        const hipsPos = posOf('Hips');
        const L1 = Math.hypot(kneePos.y, kneePos.z) * hS;
        const L2 = Math.hypot(anklePos.y, anklePos.z) * hS;
        return {
          isDigi: state.equipped['leg' + sideKey] !== 'leg_plantigrade',
          L1, L2,
          restTheta1: Math.atan2(-kneePos.z, -kneePos.y),
          restTheta2: Math.atan2(-anklePos.z, -anklePos.y),
          ankleToFootY: footPos.y * hS,
          ankleToFootZ: footPos.z * hS,
          soleBelowFoot: 0.006 * hS,
          restFootX: hipPos.x * hS,
          restFootZ: (hipsPos.z + hipPos.z + kneePos.z + anklePos.z + footPos.z) * hS,
          restSoleY: 0,
          hipLocalX: hipPos.x,
          hipLocalY: hipPos.y,
          hipLocalZ: hipPos.z,
          legLen: L1 + L2 + Math.hypot(footPos.y, footPos.z) * hS
        };
      };
      state.legMetrics = { L: side('L'), R: side('R') };
      return state.legMetrics;
    }

    function solveLegIK(sideKey, targetSoleY, targetSoleZ, footPitch, pelvisDropY, pelvisPitchX, proc) {
      if (!state.legMetrics || !state.legMetrics[sideKey]) return;
      const m = state.legMetrics[sideKey];
      const hS = state.morphs.height;

      const hipY = state.bindRootY + (1.04 + pelvisDropY + m.hipLocalY) * hS;
      const hipZ = m.hipLocalZ * hS;

      const footTargetY = targetSoleY + m.soleBelowFoot;
      const footTargetZ = targetSoleZ;

      const cf = Math.cos(footPitch), sf = Math.sin(footPitch);
      const afY = m.ankleToFootY * cf - m.ankleToFootZ * sf;
      const afZ = m.ankleToFootY * sf + m.ankleToFootZ * cf;
      const ankleTargetY = footTargetY - afY;
      const ankleTargetZ = footTargetZ - afZ;

      const dy = hipY - ankleTargetY;
      const dz = ankleTargetZ - hipZ;
      const rawDist = Math.hypot(dy, dz);
      const minDist = Math.abs(m.L1 - m.L2) + 0.005;
      const maxDist = (m.L1 + m.L2) - 0.002;
      const dist = Math.max(minDist, Math.min(maxDist, rawDist));

      const baseAngle = Math.atan2(-dz, Math.max(1e-4, dy));
      const cosAlpha = Math.max(-1, Math.min(1, (m.L1 * m.L1 + dist * dist - m.L2 * m.L2) / (2 * m.L1 * dist)));
      const cosBeta = Math.max(-1, Math.min(1, (m.L1 * m.L1 + m.L2 * m.L2 - dist * dist) / (2 * m.L1 * m.L2)));
      const alpha = Math.acos(cosAlpha);
      const beta = Math.acos(cosBeta);

      const worldTheta1 = baseAngle - alpha;
      const worldTheta2 = worldTheta1 + (Math.PI - beta);

      const hipRotX = worldTheta1 - m.restTheta1 - pelvisPitchX;
      const kneeRotX = (worldTheta2 - worldTheta1) - (m.restTheta2 - m.restTheta1);
      const ankleRotX = footPitch - (pelvisPitchX + hipRotX + kneeRotX);

      proc['Hip_' + sideKey].x = hipRotX;
      proc['Knee_' + sideKey].x = kneeRotX;
      proc['Ankle_' + sideKey].x = ankleRotX;
    }

    function updateRigAnimation(t) {
      state._lastAnimElapsed = t;
      computeLegMetrics();
      const deg2rad = Math.PI / 180;
      const mode = state.animMode;

      const proc = {};
      BONE_HIERARCHY.forEach(b => { proc[b.name] = { x: 0, y: 0, z: 0 }; });
      AFAvatarPipeline.attachLegacyAliases(proc);

      rigNodes['Root'].position.set(0, state.bindRootY, 0);
      rigNodes['Root'].scaling.setAll(state.morphs.height);
      let pelvisDropY = 0;

      if (mode !== 'tpose') {
        const jawRad = (state.drivers.jawOpen / 100) * 0.55;
        const earRad = ((state.drivers.earPerk - 50) / 50) * 0.45;
        const wingSpreadRad = ((state.drivers.wingSpread - 50) / 50) * 0.55;
        const tailCurlRad = ((state.drivers.tailCurl - 50) / 50) * 0.50;

        proc['Jaw'].x = jawRad;
        proc['Ear_L'].x = earRad;
        proc['Ear_R'].x = earRad;
        proc['Wing_L1'].y = -wingSpreadRad * 0.5;
        proc['Wing_R1'].y = wingSpreadRad * 0.5;
        proc['Wing_L2'].z = wingSpreadRad * 0.4;
        proc['Wing_R2'].z = -wingSpreadRad * 0.4;
        proc['Tail_1'].x = tailCurlRad * 0.5;
        proc['Tail_2'].x = tailCurlRad * 0.6;
        proc['Tail_3'].x = tailCurlRad * 0.6;

        const sosLiftRad = -state.sos.lift * deg2rad;
        const sosCurveRad = -(state.sos.curve * deg2rad) / 3.0;
        proc['GenBase'].x = sosLiftRad;
        proc['Gen01'].x = sosCurveRad * 0.6;
        proc['Gen02'].x = sosCurveRad;
        proc['Gen03'].x = sosCurveRad;
        proc['Gen04'].x = sosCurveRad * 0.8;
      }

      const lmL = state.legMetrics && state.legMetrics.L;
      const lmR = state.legMetrics && state.legMetrics.R;
      const restZL = lmL ? lmL.restFootZ : 0.08;
      const restZR = lmR ? lmR.restFootZ : 0.08;
      const legRatio = lmL ? (lmL.legLen / 0.96) : state.morphs.height;

      if (mode === 'tpose') {
        // Pure grounded bind T-Pose at t = 0
      } else if (mode === 'stand') {
        pelvisDropY = -0.025;
        proc['Spine1'].x = 0.03;
        proc['Chest'].x = -0.02;
        proc['Shoulder_L'].z = -0.22;
        proc['Shoulder_R'].z = 0.22;
        proc['Elbow_L'].x = -0.14;
        proc['Elbow_R'].x = -0.14;
        solveLegIK('L', 0, restZL + 0.02 * legRatio, 0, pelvisDropY, 0, proc);
        solveLegIK('R', 0, restZR - 0.02 * legRatio, 0, pelvisDropY, 0, proc);
      } else if (mode === 'combat') {
        pelvisDropY = -0.11;
        proc['Spine1'].x = 0.16;
        proc['Chest'].y = 0.18;
        proc['Head'].y = -0.14;
        proc['Jaw'].x += 0.30;
        proc['Shoulder_L'].x = -0.55;
        proc['Elbow_L'].x = -0.65;
        proc['Shoulder_R'].x = -0.35;
        proc['Elbow_R'].x = -0.75;
        solveLegIK('L', 0, restZL + 0.14 * legRatio, 0, pelvisDropY, 0, proc);
        solveLegIK('R', 0, restZR - 0.14 * legRatio, 0, pelvisDropY, 0, proc);
      } else if (mode === 'crouch') {
        pelvisDropY = -0.22;
        proc['Spine1'].x = 0.28;
        proc['Chest'].x = 0.12;
        proc['Head'].x = -0.26;
        proc['Shoulder_L'].x = -0.45;
        proc['Shoulder_L'].z = -0.12;
        proc['Elbow_L'].x = -0.55;
        proc['Shoulder_R'].x = -0.45;
        proc['Shoulder_R'].z = 0.12;
        proc['Elbow_R'].x = -0.55;
        proc['Tail_1'].x += 0.18;
        solveLegIK('L', 0, restZL + 0.12 * legRatio, 0, pelvisDropY, 0, proc);
        solveLegIK('R', 0, restZR - 0.06 * legRatio, 0, pelvisDropY, 0, proc);
      } else if (mode === 'idle') {
        pelvisDropY = -0.022 + Math.sin(t * 2.1) * 0.008;
        proc['Spine1'].x = Math.sin(t * 2.1) * 0.03;
        proc['Chest'].x = Math.sin(t * 2.1 - 0.5) * 0.04;
        proc['Head'].y = Math.sin(t * 1.1) * 0.08;
        proc['Head'].z = Math.cos(t * 0.9) * 0.04;
        proc['Ear_L'].z += Math.sin(t * 3.4) * 0.06;
        proc['Ear_R'].z -= Math.sin(t * 3.1 + 1.0) * 0.06;
        proc['Shoulder_L'].z = -0.18 + Math.sin(t * 2.1) * 0.03;
        proc['Shoulder_R'].z = 0.18 - Math.sin(t * 2.1) * 0.03;
        proc['Tail_1'].y = Math.sin(t * 2.2) * 0.18;
        proc['Tail_2'].y = Math.sin(t * 2.2 - 0.6) * 0.25;
        proc['Tail_3'].y = Math.sin(t * 2.2 - 1.2) * 0.28;
        proc['Wing_L1'].y += Math.sin(t * 2.1) * 0.08;
        proc['Wing_R1'].y -= Math.sin(t * 2.1) * 0.08;
        proc['Gen01'].x += Math.sin(t * 2.1) * 0.025;
        proc['Gen02'].x += Math.sin(t * 2.1 - 0.4) * 0.03;
        solveLegIK('L', 0, restZL, 0, pelvisDropY, 0, proc);
        solveLegIK('R', 0, restZR, 0, pelvisDropY, 0, proc);
      } else if (mode === 'walk') {
        const cycle = (t * 1.15) % 1.0;
        const w = cycle * Math.PI * 2;
        const stride = 0.20 * legRatio;
        const liftH = 0.075 * legRatio;

        const evalFoot = (phase) => {
          const p = ((phase % 1.0) + 1.0) % 1.0;
          if (p < 0.55) {
            const u = p / 0.55;
            return { zOff: stride * (1 - 2 * u), y: 0, pitch: 0 };
          } else {
            const u = (p - 0.55) / 0.45;
            const s = Math.sin(u * Math.PI);
            return { zOff: stride * (-1 + 2 * u), y: liftH * s, pitch: 0.16 * s };
          }
        };
        const footL = evalFoot(cycle);
        const footR = evalFoot(cycle + 0.5);

        const maxStrideSpread = Math.max(Math.abs(footL.zOff), Math.abs(footR.zOff));
        pelvisDropY = -0.055 - 0.045 * (maxStrideSpread / Math.max(0.01, stride)) + Math.cos(w * 2) * 0.014;

        proc['Pelvis'].y = Math.sin(w) * 0.05;
        proc['Chest'].y = -Math.sin(w) * 0.09;
        proc['Spine1'].x = 0.06;
        solveLegIK('L', footL.y, restZL + footL.zOff, footL.pitch, pelvisDropY, 0, proc);
        solveLegIK('R', footR.y, restZR + footR.zOff, footR.pitch, pelvisDropY, 0, proc);

        proc['Shoulder_L'].x = -Math.sin(w) * 0.35;
        proc['Elbow_L'].x = -0.25 - Math.sin(w) * 0.20;
        proc['Shoulder_R'].x = Math.sin(w) * 0.35;
        proc['Elbow_R'].x = -0.25 + Math.sin(w) * 0.20;
        proc['Tail_1'].y = Math.cos(w) * 0.24;
        proc['Tail_2'].y = Math.cos(w - 0.5) * 0.30;
        proc['Gen01'].y = Math.sin(w) * 0.10;
        proc['Gen02'].x += Math.cos(w * 2) * 0.08;
      } else if (mode === 'hover') {
        const f = t * 5.5;
        pelvisDropY = 0.06 + Math.sin(f) * 0.03;
        proc['Wing_L1'].y += Math.sin(f) * 0.48;
        proc['Wing_L2'].y += Math.sin(f - 0.6) * 0.38;
        proc['Wing_R1'].y -= Math.sin(f) * 0.48;
        proc['Wing_R2'].y -= Math.sin(f - 0.6) * 0.38;
        proc['Hip_L'].x = 0.22 + Math.sin(f * 0.5) * 0.06;
        proc['Hip_R'].x = 0.32 - Math.sin(f * 0.5) * 0.06;
        proc['Shoulder_L'].z = -0.25;
        proc['Shoulder_R'].z = 0.25;
        proc['Tail_1'].x += Math.sin(f * 0.5) * 0.15;
      } else if (mode === 'tailwag') {
        const wag = t * 7.5;
        pelvisDropY = -0.025;
        proc['Tail_1'].y = Math.sin(wag) * 0.42;
        proc['Tail_2'].y = Math.sin(wag - 0.5) * 0.52;
        proc['Tail_3'].y = Math.sin(wag - 1.0) * 0.55;
        proc['Head'].z = Math.sin(wag * 0.5) * 0.09;
        proc['Ear_L'].x += Math.sin(wag) * 0.12;
        proc['Ear_R'].x += Math.cos(wag) * 0.12;
        solveLegIK('L', 0, restZL, 0, pelvisDropY, 0, proc);
        solveLegIK('R', 0, restZR, 0, pelvisDropY, 0, proc);
      }

      rigNodes['Pelvis'].position.y = 1.04 + pelvisDropY;
      lastProcPose = proc;

      BONE_HIERARCHY.forEach(def => {
        const node = rigNodes[def.name];
        if (!node) return;
        const manual = state.manualBoneOffsets[def.name] || { rx: 0, ry: 0, rz: 0 };
        const p = proc[def.name];
        node.rotationQuaternion = null;
        node.rotation.set(
          p.x + (manual.rx ?? manual.x ?? 0) * deg2rad,
          p.y + (manual.ry ?? manual.y ?? 0) * deg2rad,
          p.z + (manual.rz ?? manual.z ?? 0) * deg2rad
        );
      });
    }
    // ============================================================================
    // 9. UI RENDERING, DRAG-AND-DROP & EVENT HANDLERS
    // ============================================================================
    function setSliderAriaValue(id, text) {
      const el = document.getElementById(id);
      if (el && typeof el.setAttribute === 'function') {
        el.setAttribute('aria-valuetext', text);
      }
    }

    function setTablistSelection(container, activeEl) {
      if (!container || typeof container.querySelectorAll !== 'function') return;
      const tabs = Array.from(container.querySelectorAll('[role="tab"]'));
      tabs.forEach((tab) => {
        const selected = tab === activeEl;
        tab.setAttribute('aria-selected', selected ? 'true' : 'false');
        tab.tabIndex = selected ? 0 : -1;
      });
    }

    function setupTablistKeyboard(container) {
      if (!container || typeof container.addEventListener !== 'function') return;
      container.addEventListener('keydown', (e) => {
        const tabs = Array.from(container.querySelectorAll('[role="tab"]'));
        if (!tabs.length) return;
        const idx = tabs.indexOf(document.activeElement);
        if (idx === -1) return;
        let nextIdx = -1;
        if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
          nextIdx = (idx + 1) % tabs.length;
        } else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
          nextIdx = (idx - 1 + tabs.length) % tabs.length;
        } else if (e.key === 'Home') {
          nextIdx = 0;
        } else if (e.key === 'End') {
          nextIdx = tabs.length - 1;
        }
        if (nextIdx >= 0) {
          e.preventDefault();
          const target = tabs[nextIdx];
          if (typeof target.focus === 'function') target.focus();
          if (typeof target.click === 'function') target.click();
        }
      });
    }

    function showToast(msg, options) {
      const box = document.getElementById('toast-box');
      if (!box) return;
      const msgEl = document.getElementById('toast-message');
      const actBtn = document.getElementById('toast-action');
      if (msgEl) {
        msgEl.textContent = msg;
      } else {
        box.textContent = msg;
      }
      if (actBtn) {
        if (options && options.actionLabel && typeof options.onAction === 'function') {
          actBtn.textContent = options.actionLabel;
          actBtn.classList.remove('hidden');
          actBtn.onclick = () => {
            options.onAction();
            box.classList.add('opacity-0', 'pointer-events-none');
            box.classList.remove('pointer-events-auto');
          };
        } else {
          actBtn.classList.add('hidden');
          actBtn.onclick = null;
        }
      }
      box.classList.remove('opacity-0', 'pointer-events-none');
      box.classList.add('pointer-events-auto');
      clearTimeout(window.__toastTimer);
      const duration = (options && typeof options.duration === 'number')
        ? options.duration
        : (options && options.actionLabel ? 5500 : 2400);
      window.__toastTimer = setTimeout(() => {
        box.classList.add('opacity-0', 'pointer-events-none');
        box.classList.remove('pointer-events-auto');
      }, duration);
    }

    function isPartEquipped(part) {
      if (part.isToggleAccessory) {
        return !!(state.accessories && state.accessories[part.slot]);
      }
      if (part.slot === 'arm') {
        return state.equipped.armL === part.id || state.equipped.armR === part.id;
      }
      if (part.slot === 'leg') {
        return state.equipped.legL === part.id || state.equipped.legR === part.id;
      }
      return state.equipped[part.slot] === part.id;
    }

    function _applyEquipPartCore(partId, targetSlotKey = null) {
      const part = PART_CATALOG.find(p => p.id === partId);
      if (!part) return;
      if (part.adultOnly && !state.adultContentEnabled) {
        showToast('🛡️ Enable Optional Adult Anatomy in Morphs to equip this part');
        return;
      }
      if (window.__AFHistory) window.__AFHistory.record(`Equip ${part.name}`);

      const prevAdultPelvis = hasActiveAdultPelvis();
      let changedSlots = [];
      if (part.slot === 'arm') {
        if (state.symmetry || !targetSlotKey || targetSlotKey === 'arm') {
          state.equipped.armL = part.id;
          state.equipped.armR = part.id;
          changedSlots = ['armL', 'armR'];
        } else if (targetSlotKey === 'armL' || targetSlotKey === 'armR') {
          state.equipped[targetSlotKey] = part.id;
          changedSlots = [targetSlotKey];
        } else {
          state.equipped.armL = part.id;
          state.equipped.armR = part.id;
          changedSlots = ['armL', 'armR'];
        }
      } else if (part.slot === 'leg') {
        if (state.symmetry || !targetSlotKey || targetSlotKey === 'leg') {
          state.equipped.legL = part.id;
          state.equipped.legR = part.id;
          changedSlots = ['legL', 'legR'];
        } else if (targetSlotKey === 'legL' || targetSlotKey === 'legR') {
          state.equipped[targetSlotKey] = part.id;
          changedSlots = [targetSlotKey];
        } else {
          state.equipped.legL = part.id;
          state.equipped.legR = part.id;
          changedSlots = ['legL', 'legR'];
        }
      } else {
        state.equipped[part.slot] = part.id;
        changedSlots = [part.slot];
      }

      if (part.slot === 'head' && part.id.startsWith('head_')) {
        const spKey = part.id.slice(5);
        if (SPECIES_PRESETS[spKey]) {
          state.activeSpecies = spKey;
          if (typeof updateSpeciesButtons === 'function') updateSpeciesButtons();
        }
      }

      if (part.slot === 'pelvis') {
        const sel = document.getElementById('sel-pelvis-addon');
        if (sel) sel.value = part.id;
      }

      flushPendingAvatarUpdates();
      rebuildAvatarSlots(changedSlots, { updateRigPose: part.slot === 'leg' });
      if (part.slot === 'pelvis' && hasActiveAdultPelvis() !== prevAdultPelvis) {
        avatarMeshGroup.forEach(m => {
          if (m.metadata && m.metadata.boneName) {
            computeMeshSkinWeights(m, m.metadata.boneName);
          }
        });
        if (state.showWeightHeatmap) {
          refreshSkinWeightHeatmapView();
        }
      }
      if (part.slot === 'wings') {
        updateMaterialsFromState();
      }
      renderPartsGrid();
      renderSocketDropzones();
      if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
      document.getElementById('status-text').textContent = `Equipped ${part.name} (${part.species})`;
      showToast(`✨ Equipped: ${part.name}`);
    }

    function equipPart(partId, targetSlotKey = null) {
      if (window.AFStudioLoader) {
        window.AFStudioLoader.handleEquipPart(partId, targetSlotKey, _applyEquipPartCore);
        return;
      }
      _applyEquipPartCore(partId, targetSlotKey);
    }

    function setDragHighlight3D(partId, active) {
      Object.values(socketDropIndicators).forEach(r => { r.isVisible = false; });
      const banner = document.getElementById('canvas-drop-banner');
      if (!active || !partId) {
        banner.classList.add('hidden');
        return;
      }
      const part = PART_CATALOG.find(p => p.id === partId);
      if (part && socketDropIndicators[part.slot]) {
        socketDropIndicators[part.slot].isVisible = true;
        document.getElementById('canvas-drop-label').textContent = `Drop to Bind ${part.name} onto [${part.slot.toUpperCase()}] Rig Socket`;
      }
    }

    function isTouchLayout() {
      return (window.matchMedia && window.matchMedia('(pointer: coarse)').matches) || window.innerWidth < 640;
    }

    const SOCKET_TO_CATEGORY = {
      head: 'head', ears: 'ears', torso: 'torso', armL: 'arms', armR: 'arms',
      legL: 'legs', legR: 'legs', wings: 'wings', tail: 'tail', pelvis: 'pelvis'
    };

    function socketMatchesPart(slotKey, partSlot) {
      if (!slotKey) return false;
      if (partSlot === 'arm') return slotKey === 'armL' || slotKey === 'armR';
      if (partSlot === 'leg') return slotKey === 'legL' || slotKey === 'legR';
      return slotKey === partSlot;
    }

    function updateInteractionCopy() {
      const touch = isTouchLayout();
      const helper = document.getElementById('parts-helper-copy');
      if (helper) {
        helper.textContent = touch
          ? 'Tap a part to equip, or tap a socket below to target L/R slots'
          : 'Drag onto 3D Avatar or Socket Slots below, or click to equip';
      }
      const sockLabel = document.getElementById('sockets-helper-label');
      if (sockLabel) {
        sockLabel.textContent = touch
          ? 'Active Rig Sockets (Tap to Target)'
          : 'Active Rig Sockets (Drop / Click)';
      }
    }

    function renderPartsGrid() {
      const grid = document.getElementById('parts-grid');
      const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
      const focusedPartId = activeEl && activeEl.dataset && activeEl.dataset.partId ? activeEl.dataset.partId : null;
      grid.innerHTML = '';
      const touch = isTouchLayout();

      const filtered = PART_CATALOG.filter(p =>
        (state.adultContentEnabled || !p.adultOnly) &&
        (state.activeCategory === 'all' || p.category === state.activeCategory)
      );
      filtered.forEach(part => {
        const equipped = isPartEquipped(part);
        const card = document.createElement('button');
        card.type = 'button';
        card.className = `part-card text-left rounded-lg p-2.5 bg-slate-900/90 border border-slate-800 flex flex-col justify-between ${equipped ? 'equipped' : ''}`;
        if (!touch) card.setAttribute('draggable', 'true');
        card.setAttribute('aria-pressed', equipped ? 'true' : 'false');
        card.setAttribute('aria-label', `${part.name} (${part.slot} slot)${equipped ? ', equipped' : ''}`);
        card.dataset.partId = part.id;

        card.innerHTML = `
          <div>
            <div class="flex items-center justify-between gap-1 mb-1">
              <span class="text-base" aria-hidden="true">${part.icon}</span>
              <span class="text-[11px] font-mono-code px-1.5 py-0.5 rounded bg-slate-800 text-amber-300 border border-amber-500/20">${part.badge}</span>
            </div>
            <h4 class="text-xs font-semibold text-slate-100 leading-tight">${part.name}</h4>
            <p class="text-[11px] text-slate-300 mt-1 line-clamp-2">${part.desc}</p>
          </div>
          <div class="mt-2 pt-1.5 border-t border-slate-800/80 flex items-center justify-between text-[11px]">
            <span class="text-cyan-400 font-mono-code uppercase">${part.slot}</span>
            <span class="${equipped ? 'text-amber-400 font-semibold' : 'text-slate-300'}">${equipped ? '● Equipped' : (touch ? 'Tap to Equip' : 'Drag / Click')}</span>
          </div>
        `;

        card.addEventListener('click', () => {
          const targetSlot = socketMatchesPart(state.selectedSocketKey, part.slot) ? state.selectedSocketKey : null;
          equipPart(part.id, targetSlot);
          if (typeof grid.querySelector === 'function') {
            const refreshed = grid.querySelector(`[data-part-id="${part.id}"]`);
            if (refreshed && typeof refreshed.focus === 'function') refreshed.focus();
          }
        });
        card.addEventListener('dragstart', (e) => {
          state.draggedPartId = part.id;
          if (document.body && document.body.classList) document.body.classList.add('af-dragging');
          e.dataTransfer.setData('text/plain', part.id);
          setDragHighlight3D(part.id, true);
        });
        card.addEventListener('dragend', () => {
          if (document.body && document.body.classList) document.body.classList.remove('af-dragging');
          setDragHighlight3D(null, false);
          state.draggedPartId = null;
        });

        grid.appendChild(card);
      });
      if (window.AFStudioLoader) window.AFStudioLoader.decoratePartCardsDom();

      if (focusedPartId && typeof grid.querySelector === 'function') {
        const refreshed = grid.querySelector(`[data-part-id="${focusedPartId}"]`);
        if (refreshed && typeof refreshed.focus === 'function') refreshed.focus();
      }
    }

    function cycleSocketPart(slotKey) {
      const baseSlot = (slotKey === 'armL' || slotKey === 'armR') ? 'arm'
        : (slotKey === 'legL' || slotKey === 'legR') ? 'leg'
        : slotKey;
      const compatible = PART_CATALOG.filter(p => p.slot === baseSlot);
      if (!compatible.length) return;
      const currentId = state.equipped[slotKey];
      const idx = compatible.findIndex(p => p.id === currentId);
      const next = compatible[(idx + 1) % compatible.length];
      equipPart(next.id, slotKey);
    }

    function renderSocketDropzones() {
      const container = document.getElementById('socket-dropzones');
      const activeEl = typeof document !== 'undefined' ? document.activeElement : null;
      const focusedSlotKey = activeEl && activeEl.dataset && activeEl.dataset.slotKey ? activeEl.dataset.slotKey : null;
      container.innerHTML = '';

      SOCKET_LABELS.filter(sock => state.adultContentEnabled || sock.key !== 'pelvis').forEach(sock => {
        const equippedId = state.equipped[sock.key];
        const part = PART_CATALOG.find(p => p.id === equippedId);
        const isSelected = state.selectedSocketKey === sock.key;
        const slotEl = document.createElement('button');
        slotEl.type = 'button';
        slotEl.className = `drop-slot text-left rounded bg-slate-900/95 border border-slate-800 p-1.5 flex flex-col justify-between cursor-pointer hover:border-amber-400/50 ${isSelected ? 'af-socket-selected' : ''}`;
        slotEl.dataset.slotKey = sock.key;
        slotEl.setAttribute('aria-pressed', isSelected ? 'true' : 'false');
        slotEl.setAttribute('aria-label', `${sock.label} socket: ${part ? part.name : 'None'}. Activate to target this slot.`);
        slotEl.innerHTML = `
          <span class="text-[11px] text-slate-300 uppercase font-mono-code truncate">${sock.label}</span>
          <span class="text-[11px] text-amber-300 font-medium truncate mt-0.5">${part ? part.icon + ' ' + part.species : 'None'}</span>
        `;

        slotEl.addEventListener('click', () => {
          state.selectedSocketKey = state.selectedSocketKey === sock.key ? null : sock.key;
          const cat = SOCKET_TO_CATEGORY[sock.key];
          if (state.selectedSocketKey && cat) {
            state.activeCategory = cat;
            let activeTab = null;
            document.querySelectorAll('.cat-tab').forEach(t => {
              const isMatch = t.dataset.cat === state.activeCategory;
              if (isMatch) activeTab = t;
              t.className = isMatch
                ? 'cat-tab px-2.5 py-1 rounded text-xs font-medium bg-amber-500 text-slate-950 shrink-0'
                : 'cat-tab px-2.5 py-1 rounded text-xs font-medium bg-slate-800/90 text-slate-300 hover:text-white shrink-0';
            });
            if (activeTab) setTablistSelection(document.getElementById('category-tabs'), activeTab);
            renderPartsGrid();
          }
          renderSocketDropzones();
          if (typeof container.querySelector === 'function') {
            const refreshed = container.querySelector(`[data-slot-key="${sock.key}"]`);
            if (refreshed && typeof refreshed.focus === 'function') refreshed.focus();
          }
        });
        slotEl.addEventListener('dragover', (e) => {
          e.preventDefault();
          slotEl.classList.add('drag-over');
        });
        slotEl.addEventListener('dragleave', () => {
          slotEl.classList.remove('drag-over');
        });
        slotEl.addEventListener('drop', (e) => {
          e.preventDefault();
          slotEl.classList.remove('drag-over');
          const partId = e.dataTransfer.getData('text/plain') || state.draggedPartId;
          if (partId) equipPart(partId, sock.key);
          setDragHighlight3D(null, false);
        });

        container.appendChild(slotEl);
      });

      if (focusedSlotKey && typeof container.querySelector === 'function') {
        const refreshed = container.querySelector(`[data-slot-key="${focusedSlotKey}"]`);
        if (refreshed && typeof refreshed.focus === 'function') refreshed.focus();
      }
    }

    function initBoneInspectorUI() {
      const sel = document.getElementById('sel-bone');
      const tree = document.getElementById('bone-tree-list');
      sel.innerHTML = '';
      tree.innerHTML = '';
      if (!state.adultContentEnabled && GENITAL_BONE_NAMES.has(state.selectedBone)) {
        state.selectedBone = 'Pelvis';
      }

      const visibleBones = state.adultContentEnabled
        ? BONE_HIERARCHY
        : BONE_HIERARCHY.filter(b => !GENITAL_BONE_NAMES.has(b.name));
      visibleBones.forEach((b, idx) => {
        const opt = document.createElement('option');
        opt.value = b.name;
        opt.textContent = `${idx.toString().padStart(2, '0')} — ${b.name} ${b.parent ? '(← ' + b.parent + ')' : '(ROOT)'}`;
        if (b.name === state.selectedBone) opt.selected = true;
        sel.appendChild(opt);

        const row = document.createElement('div');
        row.setAttribute('role', 'button');
        row.tabIndex = 0;
        row.setAttribute('aria-pressed', b.name === state.selectedBone ? 'true' : 'false');
        row.dataset.bone = b.name;
        row.className = `bone-row w-full text-left px-2 py-1 rounded flex items-center justify-between transition cursor-pointer ${b.name === state.selectedBone ? 'bg-amber-500/20 text-amber-300 border border-amber-500/40' : 'hover:bg-slate-800 text-slate-300'}`;
        row.innerHTML = `<span class="selectable-text">🦴 ${b.name}</span><span class="text-[11px] text-slate-300 selectable-text">${b.parent || 'Origin'}</span>`;
        row.addEventListener('click', () => {
          const selection = typeof window.getSelection === 'function' ? window.getSelection() : null;
          if (selection && selection.toString().length > 0) return;
          selectBoneInUI(b.name);
        });
        row.addEventListener('keydown', (e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            selectBoneInUI(b.name);
          }
        });
        tree.appendChild(row);
      });
    }

    function selectBoneInUI(boneName) {
      state.selectedBone = boneName;
      document.getElementById('sel-bone').value = boneName;
      const offset = state.manualBoneOffsets[boneName] || { rx: 0, ry: 0, rz: 0 };

      document.getElementById('rng-bone-rx').value = offset.rx;
      document.getElementById('rng-bone-ry').value = offset.ry;
      document.getElementById('rng-bone-rz').value = offset.rz;
      document.getElementById('val-bone-rx').textContent = `${offset.rx}°`;
      document.getElementById('val-bone-ry').textContent = `${offset.ry}°`;
      document.getElementById('val-bone-rz').textContent = `${offset.rz}°`;
      setSliderAriaValue('rng-bone-rx', `${offset.rx}°`);
      setSliderAriaValue('rng-bone-ry', `${offset.ry}°`);
      setSliderAriaValue('rng-bone-rz', `${offset.rz}°`);

      document.querySelectorAll('.bone-row').forEach(btn => {
        const active = btn.dataset.bone === boneName;
        btn.setAttribute('aria-pressed', active ? 'true' : 'false');
        btn.className = `bone-row w-full text-left px-2 py-1 rounded flex items-center justify-between transition cursor-pointer ${active ? 'bg-amber-500/20 text-amber-300 border border-amber-500/40' : 'hover:bg-slate-800 text-slate-300'}`;
      });

      updateBoneOverlayVisibility();
      refreshSkinWeightHeatmapView();
      updateRotationGizmoAttachment();
    }

    function updateBaseBodyButtons() {
      document.querySelectorAll('.base-body-btn').forEach(btn => {
        const active = btn.dataset.base === state.baseBody;
        btn.setAttribute('aria-selected', active ? 'true' : 'false');
        btn.tabIndex = active ? 0 : -1;
        btn.className = active
          ? 'base-body-btn py-1 px-1.5 rounded text-[11px] font-medium bg-cyan-500/20 text-cyan-200 border border-cyan-400/60 transition'
          : 'base-body-btn py-1 px-1.5 rounded text-[11px] font-medium bg-slate-800 text-slate-300 border border-slate-700 hover:border-cyan-400/40 transition';
      });
    }

    function updateSpeciesButtons() {
      document.querySelectorAll('.species-btn').forEach(btn => {
        const isCurrent = btn.dataset.species === state.activeSpecies;
        btn.setAttribute('aria-pressed', isCurrent ? 'true' : 'false');
        btn.className = isCurrent
          ? 'species-btn px-2.5 py-1 rounded-md text-xs font-medium bg-amber-500/20 text-amber-300 border border-amber-400/50 hover:bg-amber-500/30 transition'
          : 'species-btn px-2.5 py-1 rounded-md text-xs font-medium bg-slate-800/80 text-slate-300 border border-slate-700 hover:border-amber-400/40 transition';
      });
    }

    function applySpeciesPreset(speciesKey) {
      const preset = SPECIES_PRESETS[speciesKey];
      if (!preset) return;
      if (window.__AFHistory) window.__AFHistory.record(`Preset: ${preset.label}`);
      state.activeSpecies = speciesKey;
      if (enableCharacterName) state.characterName = '';
      state.baseBody = preset.baseBody || 'max';
      const keepPelvis = state.adultContentEnabled
        ? (state.equipped.pelvis || 'pelvis_smooth')
        : 'pelvis_smooth';
      state.equipped = { ...preset.equipped, pelvis: keepPelvis };
      state.colors = { ...preset.colors };
      state.morphs = { ...preset.morphs };
      if (window.AFStudioLoader) window.AFStudioLoader.applySpeciesAccessories(speciesKey);

      syncControlsFromState();
      updateBaseBodyButtons();
      rebuildAvatarGeometry();
      renderPartsGrid();
      renderSocketDropzones();
      if (window.__AFAutosave) window.__AFAutosave.scheduleSave();

      if (scene) setViewportStatus('ready', `36-Bone Rig Ready — ${preset.label}`);
      showToast(`🧬 Loaded ${preset.label} (${BASE_BODY_PROFILES[state.baseBody].name.split(' ')[0]})`, {
        actionLabel: 'Undo',
        onAction: () => { if (window.__AFHistory) window.__AFHistory.undo(); }
      });
    }


    // Unclamped sliders + paired numeric inputs + scoped resets +
    // safe-band fold-risk badges (ported from the per-page inline
    // handlers when the studio engine was extracted).
    const DEFAULT_MORPHS = { height: 1.0, torso: 1.0, shoulders: 1.0, muzzle: 1.0, ears: 1.0, limbs: 1.0, tail: 1.0, wings: 1.0 };
    const DEFAULT_HEAD_SHAPE = { width: 1.0, height: 1.0, muzzleWidth: 1.0, muzzleHeight: 1.0, jawWidth: 1.0, cheek: 1.0, brow: 1.0 };
    const DEFAULT_BODYSLIDE = { samson: 0, samuel: 0, samael: 0, glutes: 25, traps: 15, meaner: 20 };
    const DEFAULT_SOS = { length: 1.0, girth: 1.0, knot: 25, lift: 0, curve: 12, scrot: 1.0 };
    const MORPH_SLIDER_BOUNDS = {
      height: { min: 0.75, max: 1.85 }, torso: { min: 0.75, max: 1.45 },
      shoulders: { min: 0.80, max: 1.40 }, muzzle: { min: 0.60, max: 1.60 },
      ears: { min: 0.50, max: 1.75 }, limbs: { min: 0.75, max: 1.45 },
      tail: { min: 0.60, max: 1.65 }, wings: { min: 0.60, max: 1.60 }
    };
    const HEAD_SLIDER_BOUNDS = {
      width: { min: 0.70, max: 1.35 }, height: { min: 0.75, max: 1.30 },
      muzzleWidth: { min: 0.65, max: 1.55 }, muzzleHeight: { min: 0.65, max: 1.55 },
      jawWidth: { min: 0.65, max: 1.50 }, cheek: { min: 0.50, max: 1.70 },
      brow: { min: 0.50, max: 1.80 }
    };
    const SOS_SLIDER_BOUNDS = {
      length: { min: 0.50, max: 2.00, fmt: v => Number(v).toFixed(2) + 'x', numFmt: v => Number(v).toFixed(2) },
      girth: { min: 0.50, max: 2.00, fmt: v => Number(v).toFixed(2) + 'x', numFmt: v => Number(v).toFixed(2) },
      knot: { min: 0, max: 100, fmt: v => `${Math.round(Number(v))}%`, numFmt: v => String(Math.round(Number(v))) },
      lift: { min: -45, max: 75, fmt: v => `${Math.round(Number(v))}°`, numFmt: v => String(Math.round(Number(v))) },
      curve: { min: -35, max: 55, fmt: v => `${Math.round(Number(v))}°`, numFmt: v => String(Math.round(Number(v))) },
      scrot: { min: 0.40, max: 1.85, fmt: v => Number(v).toFixed(2) + 'x', numFmt: v => Number(v).toFixed(2) }
    };
    function formatBsdPercent(v) { return `${Math.round(Number(v) * 100) / 100}%`; }
    function formatBsdNum(v) { return String(Math.round(Number(v) * 100) / 100); }
    function getBodyslideBounds(k) {
      if (window.AFVocabulary && typeof window.AFVocabulary.getSliderBounds === 'function') {
        const b = window.AFVocabulary.getSliderBounds('bodyslide.' + k);
        if (b) return b;
      }
      if (k === 'samuel') return { min: -100, max: 200, safe_min: 0, safe_max: 200 };
      if (k === 'samael') return { min: -100, max: 100, safe_min: -100, safe_max: 100 };
      if (k === 'meaner') return { min: -50, max: 150, safe_min: -30, safe_max: 100 };
      return { min: 0, max: 100, safe_min: 0, safe_max: 100 };
    }
    function updateBodyslideWarning(k, value) {
      const badge = document.getElementById('warn-bsd-' + k);
      if (!badge || !badge.classList) return;
      const b = getBodyslideBounds(k);
      const v = Number(value);
      const outside = (window.AFVocabulary && typeof window.AFVocabulary.isOutsideSafeBounds === 'function')
        ? window.AFVocabulary.isOutsideSafeBounds('bodyslide.' + k, v)
        : (Number.isFinite(v) && (v < b.safe_min || v > b.safe_max));
      badge.classList.toggle('hidden', !outside);
      badge.title = `Fold risk: outside safe band [${b.safe_min}%, ${b.safe_max}%]`;
    }
    function bindNumericSliderPair(numEl, bounds, onApply, getCurrentFormatted) {
      if (!numEl || typeof numEl.addEventListener !== 'function') return;
      numEl.addEventListener('input', (e) => {
        const raw = String(e.target.value || '').trim();
        if (raw === '' || raw === '-' || raw === '.' || raw === '-.') return;
        const parsed = parseFloat(raw);
        if (!Number.isFinite(parsed)) return;
        if (parsed < bounds.min || parsed > bounds.max) return;
        onApply(parsed, false);
      });
      const commit = (e) => {
        const raw = String(e.target.value || '').trim();
        const parsed = parseFloat(raw);
        if (raw === '' || !Number.isFinite(parsed)) {
          e.target.value = getCurrentFormatted();
          return;
        }
        const clamped = Math.min(bounds.max, Math.max(bounds.min, parsed));
        onApply(clamped, true);
      };
      numEl.addEventListener('change', commit);
      numEl.addEventListener('blur', commit);
    }

    function syncControlsFromState() {
      if (enableCharacterName) {
        const nameInput = document.getElementById('af-char-name');
        if (nameInput && nameInput.value !== (state.characterName || '')) {
          nameInput.value = state.characterName || '';
        }
      }
      updateSpeciesButtons();

      ['primary', 'secondary', 'accent', 'glow', 'claws'].forEach(k => {
        const el = document.getElementById('col-' + k);
        const hex = document.getElementById('hex-' + k);
        if (el) el.value = state.colors[k];
        if (hex) hex.textContent = state.colors[k].toUpperCase();
      });
      const selFinish = document.getElementById('sel-finish');
      if (selFinish) selFinish.value = state.colors.finish;
      const selLight = document.getElementById('sel-lighting');
      if (selLight) selLight.value = state.lighting || 'daylight';

      ['height', 'torso', 'shoulders', 'muzzle', 'ears', 'limbs', 'tail', 'wings'].forEach(m => {
        const rng = document.getElementById('rng-morph-' + m);
        const num = document.getElementById('num-morph-' + m);
        const val = document.getElementById('val-morph-' + m);
        const text = Number(state.morphs[m]).toFixed(2) + 'x';
        if (rng) rng.value = state.morphs[m];
        if (num) num.value = Number(state.morphs[m]).toFixed(2);
        if (val) val.textContent = text;
        setSliderAriaValue('rng-morph-' + m, text);
      });

      ['width', 'height', 'muzzleWidth', 'muzzleHeight', 'jawWidth', 'cheek', 'brow'].forEach(k => {
        const domId = k === 'muzzleWidth' ? 'muzzle-width' : k === 'muzzleHeight' ? 'muzzle-height' : k === 'jawWidth' ? 'jaw-width' : k;
        const rng = document.getElementById('rng-head-' + domId);
        const num = document.getElementById('num-head-' + domId);
        const val = document.getElementById('val-head-' + domId);
        const text = Number(state.headShape[k]).toFixed(2) + 'x';
        if (rng) rng.value = state.headShape[k];
        if (num) num.value = Number(state.headShape[k]).toFixed(2);
        if (val) val.textContent = text;
        setSliderAriaValue('rng-head-' + domId, text);
      });

      // Sync Torso & Muscle Sculpting Sliders
      ['samson', 'samuel', 'samael', 'glutes', 'traps', 'meaner'].forEach(k => {
        const rng = document.getElementById('rng-bsd-' + k);
        const num = document.getElementById('num-bsd-' + k);
        const val = document.getElementById('val-bsd-' + k);
        const text = formatBsdPercent(state.bodyslide[k]);
        if (rng) rng.value = state.bodyslide[k];
        if (num) num.value = formatBsdNum(state.bodyslide[k]);
        if (val) val.textContent = text;
        setSliderAriaValue('rng-bsd-' + k, text);
        updateBodyslideWarning(k, state.bodyslide[k]);
      });

      // Sync Procedural Pose Drivers
      [
        { id: 'jaw-open', key: 'jawOpen' },
        { id: 'ear-perk', key: 'earPerk' },
        { id: 'wing-spread', key: 'wingSpread' },
        { id: 'tail-curl', key: 'tailCurl' }
      ].forEach(d => {
        const rng = document.getElementById('rng-' + d.id);
        const val = document.getElementById('val-' + d.id);
        if (rng) rng.value = state.drivers[d.key];
        if (val) val.textContent = `${state.drivers[d.key]}%`;
      });

      // Sync Pelvic Sliders
      document.getElementById('sel-pelvis-addon').value = state.equipped.pelvis || 'pelvis_smooth';
      Object.keys(SOS_SLIDER_BOUNDS).forEach(k => {
        const cfg = SOS_SLIDER_BOUNDS[k];
        const rng = document.getElementById('rng-sos-' + k);
        const num = document.getElementById('num-sos-' + k);
        const val = document.getElementById('val-sos-' + k);
        const text = cfg.fmt(state.sos[k]);
        if (rng) rng.value = state.sos[k];
        if (num) num.value = cfg.numFmt(state.sos[k]);
        if (val) val.textContent = text;
        setSliderAriaValue('rng-sos-' + k, text);
      });

      // Sync Drivers, Weight Falloff & Anim Speed aria-valuetext
      setSliderAriaValue('rng-jaw-open', `${state.drivers.jawOpen}%`);
      setSliderAriaValue('rng-ear-perk', `${state.drivers.earPerk}%`);
      setSliderAriaValue('rng-wing-spread', `${state.drivers.wingSpread}%`);
      setSliderAriaValue('rng-tail-curl', `${state.drivers.tailCurl}%`);
      setSliderAriaValue('rng-weight-falloff', state.weightFalloffSigma.toFixed(2));
      setSliderAriaValue('rng-anim-speed', state.animSpeed.toFixed(1) + 'x');
      const offset = state.manualBoneOffsets[state.selectedBone] || { rx: 0, ry: 0, rz: 0 };
      setSliderAriaValue('rng-bone-rx', `${offset.rx}°`);
      setSliderAriaValue('rng-bone-ry', `${offset.ry}°`);
      setSliderAriaValue('rng-bone-rz', `${offset.rz}°`);
      if (state.selectedBone && document.getElementById('sel-bone')) {
        selectBoneInUI(state.selectedBone);
      }
      updateBodyPlanButtons();
      renderCanonicalSlidersPanel();
      if (materials.organicSkin) updateMaterialsFromState();
      if (window.AFStudioLoader) window.AFStudioLoader.syncCanonicalControlsFromState();
      if (sculptController) sculptController.syncToolbarUI();
    }

    function renderCanonicalSlidersPanel() {
      const listEl = document.getElementById('canonical-sliders-list');
      const sumEl = document.getElementById('canonical-coupling-summary');
      if (!listEl) return;
      const derived = (state.lastCouplingEval && state.lastCouplingEval.derived) || {};
      if (sumEl) {
        const tl = Math.round((Number(derived['tissue.level'] || 0)) * 100);
        const cs = Math.round((Number(derived['power_belly.core_share'] || 0)) * 100);
        sumEl.textContent = `Tissue ${tl}% \u2022 Core ${cs}%`;
      }
      const core = state.coreSliders || {};
      const keys = Object.keys(core);
      if (!keys.length) {
        listEl.innerHTML = '<p class="text-[10px] text-slate-400">Load any of the 18 canonical presets or paste an AF1- share code to inspect active &amp; non-geometric sliders.</p>';
        return;
      }
      const cls = (window.AFCouplings && typeof window.AFCouplings.classifySliders === 'function')
        ? window.AFCouplings.classifySliders(core, 'makehuman_hm08', window.AFLibraryBundle)
        : { active: [], nonGeometric: [] };
      const rows = cls.active.concat(cls.nonGeometric);
      listEl.innerHTML = rows.map(item => {
        const badge = item.nonGeometric
          ? '<span class="non-geometric-badge px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/30 text-[9px] font-mono-code">Non-geometric</span>'
          : '<span class="px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 text-[9px] font-mono-code">Active</span>';
        return `<div class="flex items-center justify-between gap-2 py-0.5 border-b border-slate-800/60">
          <span class="truncate text-slate-300" title="${item.id}">${item.label}</span>
          <span class="flex items-center gap-1.5 shrink-0"><span class="font-mono-code text-cyan-300">${Number(item.value).toFixed(2)}</span>${badge}</span>
        </div>`;
      }).join('');
    }

    function planRigs() {
      return (typeof window !== 'undefined' && window.AFPlanRigs) || null;
    }

    function updateBodyPlanButtons() {
      const rigs = planRigs();
      document.querySelectorAll('.body-plan-btn').forEach(btn => {
        const active = btn.dataset.plan === state.bodyPlan;
        btn.className = active
          ? 'body-plan-btn py-1 px-1.5 rounded text-[11px] font-medium bg-amber-500/20 text-amber-200 border border-amber-400/60 transition'
          : 'body-plan-btn py-1 px-1.5 rounded text-[11px] font-medium bg-slate-800 text-slate-300 border border-slate-700 hover:border-amber-400/40 transition';
        btn.setAttribute('aria-pressed', active ? 'true' : 'false');
      });
      const isBiped = state.bodyPlan === 'plan.biped';
      document.querySelectorAll('.leg-style-btn').forEach(btn => {
        const active = btn.dataset.legStyle === state.legStyle;
        btn.disabled = !isBiped;
        btn.setAttribute('aria-pressed', active && isBiped ? 'true' : 'false');
        btn.className = (active && isBiped)
          ? 'leg-style-btn py-1 px-1.5 rounded text-[10px] font-medium bg-cyan-500/20 text-cyan-200 border border-cyan-400/60 transition'
          : `leg-style-btn py-1 px-1.5 rounded text-[10px] font-medium bg-slate-800 text-slate-300 border border-slate-700 hover:border-cyan-400/40 transition ${isBiped ? '' : 'opacity-40 cursor-not-allowed'}`;
      });
      const lbl = document.getElementById('lbl-rig-contract');
      if (lbl) lbl.textContent = isBiped ? `${state.bodyPlan} \u2022 ${state.legStyle}` : state.bodyPlan;
      const scopeLbl = document.getElementById('lbl-plan-slider-scope');
      if (scopeLbl) scopeLbl.textContent = state.bodyPlan;
      document.querySelectorAll('.plan-slider-row').forEach(row => {
        const sid = row.dataset.planSlider;
        const supported = rigs ? rigs.isSliderSupported(sid, state.bodyPlan) : false;
        row.classList.toggle('opacity-40', !supported);
        const inp = row.querySelector('input[type="range"]');
        if (inp) inp.disabled = !supported;
      });
      [['plan.foreleg.length', 'plan-foreleg'], ['plan.hindleg.length', 'plan-hindleg'],
       ['serpent.length', 'serpent-length'], ['serpent.girth', 'serpent-girth']].forEach(([sid, domId]) => {
        const rng = document.getElementById('rng-' + domId);
        const val = document.getElementById('val-' + domId);
        const v = Number((state.planParams || {})[sid] ?? 1.0);
        if (rng) rng.value = v;
        if (val) val.textContent = v.toFixed(2) + 'x';
        setSliderAriaValue('rng-' + domId, v.toFixed(2) + 'x');
      });
    }

    function setBodyPlan(newPlan) {
      const rigs = planRigs();
      if (!newPlan || newPlan === state.bodyPlan) return;
      if (!state.planSliders || typeof state.planSliders !== 'object') state.planSliders = {};
      if (!state.inventory || typeof state.inventory !== 'object') state.inventory = {};
      state.planSliders[state.bodyPlan] = { ...state.planParams };
      const defaults = rigs ? rigs.DEFAULT_PLAN_PARAMS : state.planParams;
      state.planParams = { ...defaults, ...(state.planSliders[newPlan] || {}) };
      if (rigs) {
        const prevExcluded = new Set(rigs.getExcludedSlots(state.bodyPlan));
        const nextExcluded = new Set(rigs.getExcludedSlots(newPlan));
        nextExcluded.forEach(slotKey => {
          if (state.equipped[slotKey]) {
            state.inventory[slotKey] = state.equipped[slotKey];
            delete state.equipped[slotKey];
          }
        });
        prevExcluded.forEach(slotKey => {
          if (!nextExcluded.has(slotKey) && !state.equipped[slotKey] && state.inventory[slotKey]) {
            state.equipped[slotKey] = state.inventory[slotKey];
            delete state.inventory[slotKey];
          }
        });
      }
      state.bodyPlan = newPlan;
      updateBodyPlanButtons();
      syncControlsFromState();
      rebuildAvatarGeometry();
      renderPartsGrid();
      renderSocketDropzones();
      const boneCount = rigs ? rigs.getRigHierarchy(state.bodyPlan, state.legStyle).length : 36;
      const statusEl = document.getElementById('status-text');
      if (statusEl) statusEl.textContent = `Plan Contract: ${state.bodyPlan} (${boneCount} Bones)`;
      showToast(`\u{1F9EC} Switched body plan to ${state.bodyPlan}`);
      if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
    }

    function setLegStyle(newStyle) {
      const rigs = planRigs();
      const style = newStyle === 'digitigrade' ? 'digitigrade' : 'plantigrade';
      if (style === state.legStyle) return;
      state.legStyle = style;
      if (state.bodyPlan === 'plan.biped') {
        if (style === 'plantigrade') {
          state.equipped.legL = 'leg_plantigrade';
          state.equipped.legR = 'leg_plantigrade';
        } else if (state.equipped.legL === 'leg_plantigrade') {
          state.equipped.legL = 'leg_digitigrade';
          state.equipped.legR = 'leg_digitigrade';
        }
      }
      updateBodyPlanButtons();
      rebuildAvatarGeometry();
      renderPartsGrid();
      renderSocketDropzones();
      const boneCount = rigs ? rigs.getRigHierarchy(state.bodyPlan, state.legStyle).length : 36;
      showToast(`\u{1F43E} Leg style: ${style} (${boneCount} bones)`);
      if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
    }

    function syncAdultContentUI() {
      const enabled = !!state.adultContentEnabled;
      const chk = document.getElementById('chk-adult-content');
      if (chk) chk.checked = enabled;
      const badge = document.getElementById('badge-adult-mode');
      if (badge) {
        badge.textContent = enabled ? 'ADULT' : 'SFW';
        badge.className = enabled
          ? 'text-[11px] font-mono-code px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/30'
          : 'text-[11px] font-mono-code px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30';
      }
      const sosPanel = document.getElementById('sos-controls-panel');
      if (sosPanel) sosPanel.classList.toggle('hidden', !enabled);
      const pelvisTab = document.getElementById('cat-tab-pelvis');
      if (pelvisTab) pelvisTab.classList.toggle('hidden', !enabled);
      if (window.AFStudioLoader && typeof window.AFStudioLoader.syncAdultGateUI === 'function') {
        window.AFStudioLoader.syncAdultGateUI();
      }
    }

    function setAdultContentEnabled(enabled, options = {}) {
      const next = !!enabled;
      const persist = options.persist !== false;
      const silent = !!options.silent;
      state.adultContentEnabled = next;
      if (persist) saveAdultContentPreference(next);

      if (!next) {
        if (isAdultPelvisPart(state.equipped.pelvis)) {
          state.equipped.pelvis = 'pelvis_smooth';
        }
        if (state.activeCategory === 'pelvis') {
          state.activeCategory = 'all';
          document.querySelectorAll('.cat-tab').forEach(t => {
            t.className = t.dataset.cat === state.activeCategory
              ? 'cat-tab px-2.5 py-1 rounded text-xs font-medium bg-amber-500 text-slate-950 shrink-0'
              : 'cat-tab px-2.5 py-1 rounded text-xs font-medium bg-slate-800/90 text-slate-300 hover:text-white shrink-0';
          });
        }
        if (GENITAL_BONE_NAMES.has(state.selectedBone)) {
          state.selectedBone = 'Pelvis';
        }
      }

      syncAdultContentUI();
      initBoneInspectorUI();
      renderPartsGrid();
      renderSocketDropzones();
      syncControlsFromState();
      rebuildAvatarGeometry();
      if (!silent) {
        showToast(next
          ? '🔓 Optional adult anatomy enabled (saved locally)'
          : '🛡️ SFW mode enabled — smooth pelvis restored');
      }
    }

    function bindUIEvents() {
      setupTablistKeyboard(document.getElementById('base-body-tabs'));
      setupTablistKeyboard(document.getElementById('category-tabs'));
      setupTablistKeyboard(document.getElementById('anim-tabs'));
      setupTablistKeyboard(document.getElementById('inspector-tabs'));

      const renderCanvasEl = document.getElementById('renderCanvas');
      if (renderCanvasEl && typeof renderCanvasEl.addEventListener === 'function') {
        renderCanvasEl.addEventListener('pointerdown', () => {
          if (document.body && document.body.classList) document.body.classList.add('af-dragging');
        });
      }
      const clearDragging = () => {
        if (document.body && document.body.classList) document.body.classList.remove('af-dragging');
      };
      if (typeof window.addEventListener === 'function') {
        window.addEventListener('pointerup', clearDragging);
        window.addEventListener('pointercancel', clearDragging);
        window.addEventListener('dragend', clearDragging);
        window.addEventListener('drop', clearDragging);
      }

      const adultChk = document.getElementById('chk-adult-content');
      if (adultChk) {
        adultChk.addEventListener('change', (e) => {
          setAdultContentEnabled(e.target.checked);
        });
      }
      document.querySelectorAll('.species-btn').forEach(btn => {
        btn.addEventListener('click', () => applySpeciesPreset(btn.dataset.species));
      });
      document.querySelectorAll('.body-plan-btn').forEach(btn => {
        btn.addEventListener('click', () => setBodyPlan(btn.dataset.plan));
      });
      document.querySelectorAll('.leg-style-btn').forEach(btn => {
        btn.addEventListener('click', () => setLegStyle(btn.dataset.legStyle));
      });
      [['plan.foreleg.length', 'plan-foreleg'], ['plan.hindleg.length', 'plan-hindleg'],
       ['serpent.length', 'serpent-length'], ['serpent.girth', 'serpent-girth']].forEach(([sid, domId]) => {
        const rng = document.getElementById('rng-' + domId);
        if (!rng) return;
        rng.addEventListener('input', (e) => {
          const v = parseFloat(e.target.value);
          if (!isFinite(v)) return;
          if (!state.planParams || typeof state.planParams !== 'object') state.planParams = {};
          state.planParams[sid] = v;
          const val = document.getElementById('val-' + domId);
          if (val) val.textContent = v.toFixed(2) + 'x';
          setSliderAriaValue('rng-' + domId, v.toFixed(2) + 'x');
          scheduleAvatarUpdate({ slots: ['legL', 'legR', 'tail'] });
          if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
        });
      });

      document.querySelectorAll('.base-body-btn').forEach(btn => {
        btn.addEventListener('click', () => {
          if (window.__AFHistory) window.__AFHistory.record(`Base body: ${btn.dataset.base}`);
          state.baseBody = btn.dataset.base;
          updateBaseBodyButtons();
          rebuildAvatarGeometry();
          if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
          const profile = BASE_BODY_PROFILES[state.baseBody];
          if (scene) setViewportStatus('ready', `Base Proportions: ${profile.name}`);
          showToast(`📐 Applied ${profile.name}`);
        });
      });

      const undoBtn = document.getElementById('btn-undo');
      const redoBtn = document.getElementById('btn-redo');
      if (!window.AFHistoryManager) {
        if (undoBtn) undoBtn.addEventListener('click', () => { if (window.__AFHistory) window.__AFHistory.undo(); });
        if (redoBtn) redoBtn.addEventListener('click', () => { if (window.__AFHistory) window.__AFHistory.redo(); });
      }

      const toggleOverlayBtn = document.getElementById('btn-toggle-external-overlay');
      if (toggleOverlayBtn) {
        toggleOverlayBtn.addEventListener('click', () => {
          state.externalOverlayMode = !state.externalOverlayMode;
          updateExternalModelVisibility();
          showToast(state.externalOverlayMode ? '👁️ Procedural avatar overlay ON' : '👁️ Procedural avatar hidden');
        });
      }
      const clearExternalBtn = document.getElementById('btn-clear-external-glb');
      if (clearExternalBtn) {
        clearExternalBtn.addEventListener('click', clearExternalGlbModel);
      }

      const fileInput = document.getElementById('file-import-glb');
      document.getElementById('btn-import-glb').addEventListener('click', () => {
        fileInput.click();
      });
      const clearGlbBtn = document.getElementById('btn-clear-glb');
      if (clearGlbBtn) {
        clearGlbBtn.addEventListener('click', () => clearImportedGlbPreview());
      }
      fileInput.addEventListener('change', (e) => {
        if (e.target.files && e.target.files[0]) {
          handleImportedFile(e.target.files[0]);
          e.target.value = '';
        }
      });

      const jsonInput = document.getElementById('file-import-json');
      const jsonBtn = document.getElementById('btn-import-json');
      if (jsonBtn && jsonInput) {
        jsonBtn.addEventListener('click', () => jsonInput.click());
        jsonInput.addEventListener('change', (e) => {
          if (e.target.files && e.target.files[0]) {
            handleImportedFile(e.target.files[0]);
            e.target.value = '';
          }
        });
      }

      document.querySelectorAll('.cat-tab').forEach(tab => {
        tab.addEventListener('click', () => {
          state.activeCategory = tab.dataset.cat;
          setTablistSelection(document.getElementById('category-tabs'), tab);
          document.querySelectorAll('.cat-tab').forEach(t => {
            t.className = t.dataset.cat === state.activeCategory
              ? 'cat-tab px-2.5 py-1 rounded text-xs font-medium bg-amber-500 text-slate-950 shrink-0'
              : 'cat-tab px-2.5 py-1 rounded text-xs font-medium bg-slate-800/90 text-slate-300 hover:text-white shrink-0';
          });
          renderPartsGrid();
        });
      });

      document.getElementById('chk-symmetry').addEventListener('change', (e) => {
        state.symmetry = e.target.checked;
      });

      ensureSculptController();
      sculptController.mountToolbar(document.getElementById('sculpt-toolbar-root'));

      const canvasContainer = document.getElementById('canvas-container');
      const banner = document.getElementById('canvas-drop-banner');
      canvasContainer.addEventListener('dragover', (e) => {
        e.preventDefault();
        banner.classList.remove('hidden');
      });
      canvasContainer.addEventListener('dragleave', () => {
        banner.classList.add('hidden');
      });
      canvasContainer.addEventListener('drop', (e) => {
        e.preventDefault();
        banner.classList.add('hidden');
        if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
          handleImportedFile(e.dataTransfer.files[0]);
          return;
        }
        const partId = e.dataTransfer.getData('text/plain') || state.draggedPartId;
        if (partId) equipPart(partId);
        setDragHighlight3D(null, false);
      });

      document.querySelectorAll('.anim-btn').forEach(btn => {
        btn.addEventListener('click', () => {
          state.animMode = btn.dataset.anim;
          setTablistSelection(document.getElementById('anim-tabs'), btn);
          document.querySelectorAll('.anim-btn').forEach(b => {
            b.className = b.dataset.anim === state.animMode
              ? 'anim-btn px-2 py-1 rounded text-xs font-medium bg-amber-500 text-slate-950 transition'
              : 'anim-btn px-2 py-1 rounded text-xs font-medium bg-slate-800/90 text-slate-300 hover:bg-slate-700 transition';
          });
          const lbl = document.getElementById('lbl-active-anim');
          if (lbl) lbl.textContent = '▶ ' + btn.textContent.trim().split(' ')[0];
        });
      });

      document.getElementById('rng-anim-speed').addEventListener('input', (e) => {
        state.animSpeed = parseFloat(e.target.value);
        const text = state.animSpeed.toFixed(1) + 'x';
        document.getElementById('lbl-anim-speed').textContent = text;
        setSliderAriaValue('rng-anim-speed', text);
      });

      // Skin Weight Heatmap Toggle & Falloff Envelope Slider
      document.getElementById('btn-toggle-weights').addEventListener('click', (e) => {
        state.showWeightHeatmap = !state.showWeightHeatmap;
        e.currentTarget.textContent = `🔥 Skin Weights: ${state.showWeightHeatmap ? 'ON' : 'OFF'}`;
        e.currentTarget.setAttribute('aria-pressed', state.showWeightHeatmap ? 'true' : 'false');
        document.getElementById('weight-legend-banner').classList.toggle('hidden', !state.showWeightHeatmap);
        refreshSkinWeightHeatmapView();
      });

      const gizmoBtn = document.getElementById('btn-toggle-gizmo');
      if (gizmoBtn) {
        gizmoBtn.addEventListener('click', (e) => {
          state.showGizmo = !state.showGizmo;
          if (state.showGizmo) initRotationGizmo();
          e.currentTarget.textContent = `🔄 3D Gizmo: ${state.showGizmo ? 'ON' : 'OFF'}`;
          e.currentTarget.setAttribute('aria-pressed', state.showGizmo ? 'true' : 'false');
          updateRotationGizmoAttachment();
        });
      }

      document.getElementById('rng-weight-falloff').addEventListener('input', (e) => {
        state.weightFalloffSigma = parseFloat(e.target.value);
        document.getElementById('val-weight-falloff').textContent = state.weightFalloffSigma.toFixed(2) + 'σ';
        setSliderAriaValue('rng-weight-falloff', state.weightFalloffSigma.toFixed(2));
        scheduleAvatarUpdate({ skinWeights: true });
      });

      document.getElementById('btn-toggle-smoothing').addEventListener('click', (e) => {
        state.highSubD = !state.highSubD;
        e.currentTarget.textContent = `✨ Mesh Detail: ${state.highSubD ? 'HIGH' : 'BASE'}`;
        e.currentTarget.setAttribute('aria-pressed', state.highSubD ? 'true' : 'false');
        rebuildAvatarGeometry();
      });

      document.getElementById('btn-toggle-skeleton').addEventListener('click', (e) => {
        state.showSkeleton = !state.showSkeleton;
        e.currentTarget.textContent = `🦴 Skeleton Overlay: ${state.showSkeleton ? 'ON' : 'OFF'}`;
        e.currentTarget.setAttribute('aria-pressed', state.showSkeleton ? 'true' : 'false');
        updateBoneOverlayVisibility();
      });

      document.getElementById('btn-toggle-wireframe').addEventListener('click', (e) => {
        state.wireframe = !state.wireframe;
        e.currentTarget.classList.toggle('border-amber-400', state.wireframe);
        e.currentTarget.setAttribute('aria-pressed', state.wireframe ? 'true' : 'false');
        updateMaterialsFromState();
      });

      const retryBtn = document.getElementById('btn-retry-3d');
      if (retryBtn) {
        retryBtn.addEventListener('click', () => {
          initBabylon();
        });
      }

      document.getElementById('btn-reset-cam').addEventListener('click', () => {
        if (!camera) return;
        camera.alpha = Math.PI / 2.22;
        camera.beta = Math.PI / 2.25;
        camera.radius = 2.95;
        camera.target.set(0, 0.92, 0);
      });

      document.querySelectorAll('.rtab-btn').forEach(btn => {
        btn.addEventListener('click', () => {
          const target = btn.dataset.rtab;
          setTablistSelection(document.getElementById('inspector-tabs'), btn);
          ['rig', 'morphs', 'materials'].forEach(k => {
            document.getElementById('rtab-content-' + k).classList.toggle('hidden', k !== target);
          });
          document.querySelectorAll('.rtab-btn').forEach(b => {
            b.className = b.dataset.rtab === target
              ? 'rtab-btn py-1.5 rounded text-xs font-semibold bg-amber-500 text-slate-950 transition'
              : 'rtab-btn py-1.5 rounded text-xs font-semibold bg-slate-800/70 text-slate-300 hover:text-white transition';
          });
        });
      });

      document.getElementById('sel-bone').addEventListener('change', (e) => {
        selectBoneInUI(e.target.value);
      });

      ['rx', 'ry', 'rz'].forEach(axis => {
        document.getElementById('rng-bone-' + axis).addEventListener('input', (e) => {
          if (window.__AFHistory) window.__AFHistory.scheduleGesture(`Rotate ${state.selectedBone}`);
          const val = parseFloat(e.target.value);
          state.manualBoneOffsets[state.selectedBone][axis] = val;
          const text = `${val}°`;
          document.getElementById('val-bone-' + axis).textContent = text;
          setSliderAriaValue('rng-bone-' + axis, text);
          if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
        });
      });

      document.getElementById('btn-reset-single-bone').addEventListener('click', () => {
        if (window.__AFHistory) window.__AFHistory.record(`Zero ${state.selectedBone}`);
        state.manualBoneOffsets[state.selectedBone] = { rx: 0, ry: 0, rz: 0 };
        selectBoneInUI(state.selectedBone);
        if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
        showToast(`🦴 Zeroed ${state.selectedBone}`, {
          actionLabel: 'Undo',
          onAction: () => { if (window.__AFHistory) window.__AFHistory.undo(); }
        });
      });

      document.getElementById('btn-reset-pose').addEventListener('click', () => {
        if (window.__AFHistory) window.__AFHistory.record('Reset All Bones');
        Object.keys(state.manualBoneOffsets).forEach(k => {
          state.manualBoneOffsets[k] = { rx: 0, ry: 0, rz: 0 };
        });
        state.handPose = { fingerCurl: 0, thumbCurl: 0, spread: 0 };
        ['finger-curl', 'thumb-curl', 'finger-spread'].forEach(id => {
          const r = document.getElementById('rng-' + id);
          const v = document.getElementById('val-' + id);
          if (r) r.value = 0;
          if (v) v.textContent = '0%';
        });
        selectBoneInUI(state.selectedBone);
        if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
        showToast(`🦴 Reset all ${BONE_HIERARCHY.length} bones to rest pose`, {
          actionLabel: 'Undo',
          onAction: () => { if (window.__AFHistory) window.__AFHistory.undo(); }
        });
      });

      const HAND_PRESETS = {
        open:    { fingerCurl: 0,  thumbCurl: 0,  spread: 35, mode: null },
        relaxed: { fingerCurl: 28, thumbCurl: 20, spread: 5,  mode: null },
        fist:    { fingerCurl: 95, thumbCurl: 85, spread: -10, mode: null },
        claw:    { fingerCurl: 80, thumbCurl: 55, spread: 45, mode: 'claw' },
        point:   { fingerCurl: 92, thumbCurl: 65, spread: 0,  mode: 'point' }
      };
      document.querySelectorAll('.hand-preset-btn').forEach(btn => {
        btn.addEventListener('click', () => {
          const preset = HAND_PRESETS[btn.dataset.hand];
          if (!preset) return;
          if (window.__AFHistory) window.__AFHistory.record(`Hand preset: ${btn.dataset.hand}`);
          state.handPose.fingerCurl = preset.fingerCurl;
          state.handPose.thumbCurl = preset.thumbCurl;
          state.handPose.spread = preset.spread;
          [['finger-curl', preset.fingerCurl], ['thumb-curl', preset.thumbCurl], ['finger-spread', preset.spread]].forEach(([id, val]) => {
            const r = document.getElementById('rng-' + id);
            const v = document.getElementById('val-' + id);
            if (r) r.value = val;
            if (v) v.textContent = `${val}%`;
          });
          applyHandCurlSliders(preset.mode);
        });
      });
      [
        { id: 'finger-curl', key: 'fingerCurl' },
        { id: 'thumb-curl', key: 'thumbCurl' },
        { id: 'finger-spread', key: 'spread' }
      ].forEach(b => {
        const el = document.getElementById('rng-' + b.id);
        if (!el) return;
        el.addEventListener('input', (e) => {
          if (window.__AFHistory) window.__AFHistory.scheduleGesture(`Hand ${b.key}`);
          state.handPose[b.key] = parseFloat(e.target.value);
          const v = document.getElementById('val-' + b.id);
          if (v) v.textContent = `${state.handPose[b.key]}%`;
          applyHandCurlSliders(null);
        });
      });

      const driverBindings = [
        { id: 'jaw-open', key: 'jawOpen' },
        { id: 'ear-perk', key: 'earPerk' },
        { id: 'wing-spread', key: 'wingSpread' },
        { id: 'tail-curl', key: 'tailCurl' }
      ];
      driverBindings.forEach(d => {
        document.getElementById('rng-' + d.id).addEventListener('input', (e) => {
          if (window.__AFHistory) window.__AFHistory.scheduleGesture(`Driver ${d.key}`);
          state.drivers[d.key] = parseFloat(e.target.value);
          const text = `${state.drivers[d.key]}%`;
          document.getElementById('val-' + d.id).textContent = text;
          setSliderAriaValue('rng-' + d.id, text);
          if (d.key === 'jawOpen') updateFangVisibility();
          if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
        });
      });

      ['width', 'height', 'muzzle-width', 'muzzle-height', 'jaw-width', 'cheek', 'brow'].forEach(k => {
        const key = k === 'muzzle-width' ? 'muzzleWidth' : k === 'muzzle-height' ? 'muzzleHeight' : k === 'jaw-width' ? 'jawWidth' : k;
        const rng = document.getElementById('rng-head-' + k);
        const num = document.getElementById('num-head-' + k);
        const resetBtn = document.getElementById('reset-head-' + k);
        const applyHead = (v, syncNum, isReset = false) => {
          if (window.__AFHistory) {
            if (isReset) window.__AFHistory.record(`Reset Head ${key}`);
            else window.__AFHistory.scheduleGesture(`Head ${key}`);
          }
          state.headShape[key] = v;
          if (rng) rng.value = v;
          if (syncNum && num) num.value = Number(v).toFixed(2);
          const text = Number(v).toFixed(2) + 'x';
          const valEl = document.getElementById('val-head-' + k);
          if (valEl) valEl.textContent = text;
          setSliderAriaValue('rng-head-' + k, text);
          if (window.AFStudioLoader) window.AFStudioLoader.applyLiveSliders();
          else scheduleAvatarUpdate({ slots: ['head'] });
          if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
        };
        if (rng) {
          rng.addEventListener('input', (e) => applyHead(parseFloat(e.target.value), true));
          rng.addEventListener('change', () => {
            if (window.AFStudioLoader) return;
            flushPendingAvatarUpdates();
            if (shellFurDirty) shellFurManager.scheduleSync(rebuildShellFur, 50);
          });
        }
        bindNumericSliderPair(num, HEAD_SLIDER_BOUNDS[key], applyHead, () => Number(state.headShape[key]).toFixed(2));
        if (resetBtn) resetBtn.addEventListener('click', () => applyHead(DEFAULT_HEAD_SHAPE[key], true, true));
      });

      document.getElementById('btn-reset-head-shape').addEventListener('click', () => {
        if (window.__AFHistory) window.__AFHistory.record('Reset Head Shape');
        state.headShape = { ...DEFAULT_HEAD_SHAPE };
        syncControlsFromState();
        if (window.AFStudioLoader) window.AFStudioLoader.applyLiveSliders();
        else {
          flushPendingAvatarUpdates();
          rebuildAvatarSlots(['head']);
        }
        if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
        showToast('🦊 Reset head proportions', {
          actionLabel: 'Undo',
          onAction: () => { if (window.__AFHistory) window.__AFHistory.undo(); }
        });
      });

      const MORPH_DIRTY_MAP = {
        height: { fullRebuild: true },
        torso: { rigPose: true, slots: ['torso', 'pelvis'] },
        shoulders: { rigPose: true, slots: ['torso', 'armL', 'armR'] },
        muzzle: { slots: ['head'] },
        ears: { slots: ['ears'] },
        limbs: { slots: ['armL', 'armR', 'legL', 'legR'] },
        tail: { rigPose: true, slots: ['tail'] },
        wings: { slots: ['wings'] }
      };
      ['height', 'torso', 'shoulders', 'muzzle', 'ears', 'limbs', 'tail', 'wings'].forEach(m => {
        const rng = document.getElementById('rng-morph-' + m);
        const num = document.getElementById('num-morph-' + m);
        const resetBtn = document.getElementById('reset-morph-' + m);
        const applyMorph = (v, syncNum, isReset = false) => {
          if (window.__AFHistory) {
            if (isReset) window.__AFHistory.record(`Reset Morph ${m}`);
            else window.__AFHistory.scheduleGesture(`Morph ${m}`);
          }
          state.morphs[m] = v;
          if (rng) rng.value = v;
          if (syncNum && num) num.value = Number(v).toFixed(2);
          const text = Number(v).toFixed(2) + 'x';
          const valEl = document.getElementById('val-morph-' + m);
          if (valEl) valEl.textContent = text;
          setSliderAriaValue('rng-morph-' + m, text);
          if (window.AFStudioLoader) window.AFStudioLoader.applyLiveSliders();
          else scheduleAvatarUpdate(MORPH_DIRTY_MAP[m]);
          if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
        };
        if (rng) {
          rng.addEventListener('input', (e) => applyMorph(parseFloat(e.target.value), true));
          rng.addEventListener('change', () => {
            if (window.AFStudioLoader) return;
            flushPendingAvatarUpdates();
            if (shellFurDirty) shellFurManager.scheduleSync(rebuildShellFur, 50);
          });
        }
        bindNumericSliderPair(num, MORPH_SLIDER_BOUNDS[m], applyMorph, () => Number(state.morphs[m]).toFixed(2));
        if (resetBtn) {
          resetBtn.addEventListener('click', () => {
            const preset = SPECIES_PRESETS[state.activeSpecies];
            const defVal = (preset && preset.morphs && typeof preset.morphs[m] === 'number') ? preset.morphs[m] : DEFAULT_MORPHS[m];
            applyMorph(defVal, true, true);
          });
        }
      });

      // Torso & Muscle Sculpting Sliders — live coupled morph target influences (zero mesh rebuilds)
      const BODYSLIDE_DIRTY_MAP = {
        samson: { rigPose: true, slots: ['torso', 'armL', 'armR', 'legL', 'legR'] },
        samuel: { rigPose: true, slots: ['torso', 'legL', 'legR'] },
        samael: { rigPose: true, slots: ['torso', 'armL', 'armR'] },
        glutes: { slots: ['torso'] },
        traps: { slots: ['torso'] },
        meaner: { slots: ['head'] }
      };
      ['samson', 'samuel', 'samael', 'glutes', 'traps', 'meaner'].forEach(k => {
        const rng = document.getElementById('rng-bsd-' + k);
        const num = document.getElementById('num-bsd-' + k);
        const resetBtn = document.getElementById('reset-bsd-' + k);
        const bounds = getBodyslideBounds(k);
        const applyBsd = (v, syncNum, isReset = false) => {
          if (window.__AFHistory) {
            if (isReset) window.__AFHistory.record(`Reset BodySlide ${k}`);
            else window.__AFHistory.scheduleGesture(`BodySlide ${k}`);
          }
          state.bodyslide[k] = v;
          if (rng) rng.value = v;
          if (syncNum && num) num.value = formatBsdNum(v);
          const text = formatBsdPercent(v);
          const valEl = document.getElementById('val-bsd-' + k);
          if (valEl) valEl.textContent = text;
          setSliderAriaValue('rng-bsd-' + k, text);
          updateBodyslideWarning(k, v);
          if (window.AFStudioLoader) window.AFStudioLoader.applyLiveSliders();
          else scheduleAvatarUpdate(BODYSLIDE_DIRTY_MAP[k]);
          if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
        };
        if (rng) {
          rng.addEventListener('input', (e) => applyBsd(parseFloat(e.target.value), true));
          rng.addEventListener('change', () => {
            if (window.AFStudioLoader) return;
            flushPendingAvatarUpdates();
            if (shellFurDirty) shellFurManager.scheduleSync(rebuildShellFur, 50);
          });
        }
        bindNumericSliderPair(num, bounds, applyBsd, () => formatBsdNum(state.bodyslide[k]));
        if (resetBtn) resetBtn.addEventListener('click', () => applyBsd(DEFAULT_BODYSLIDE[k], true, true));
      });

      const btnResetBodyslide = document.getElementById('btn-reset-bodyslide');
      if (btnResetBodyslide) {
        btnResetBodyslide.addEventListener('click', () => {
          if (window.__AFHistory) window.__AFHistory.record('Reset BodySlide');
          state.bodyslide = { ...DEFAULT_BODYSLIDE };
          syncControlsFromState();
          if (window.AFStudioLoader) window.AFStudioLoader.applyLiveSliders();
          else rebuildAvatarGeometry();
          if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
        });
      }

      // Pelvic Anatomy Sliders
      document.getElementById('sel-pelvis-addon').addEventListener('change', (e) => {
        equipPart(e.target.value, 'pelvis');
      });

      const SOS_DIRTY_MAP = {
        length: () => ({ rigPose: true, slots: ['pelvis'] }),
        girth: () => (state.equipped.pelvis && state.equipped.pelvis !== 'pelvis_smooth') ? { slots: ['pelvis'] } : null,
        knot: () => (state.equipped.pelvis && state.equipped.pelvis !== 'pelvis_smooth') ? { slots: ['pelvis'] } : null,
        lift: () => null,
        curve: () => null,
        scrot: () => ({ rigPose: true, slots: ['pelvis'] })
      };
      Object.keys(SOS_SLIDER_BOUNDS).forEach(k => {
        const cfg = SOS_SLIDER_BOUNDS[k];
        const rng = document.getElementById('rng-sos-' + k);
        const num = document.getElementById('num-sos-' + k);
        const resetBtn = document.getElementById('reset-sos-' + k);
        const applySos = (v, syncNum, isReset = false) => {
          if (window.__AFHistory) {
            if (isReset) window.__AFHistory.record(`Reset SoS ${k}`);
            else window.__AFHistory.scheduleGesture(`SoS ${k.charAt(0).toUpperCase() + k.slice(1)}`);
          }
          state.sos[k] = v;
          if (rng) rng.value = v;
          if (syncNum && num) num.value = cfg.numFmt(v);
          const text = cfg.fmt(v);
          const valEl = document.getElementById('val-sos-' + k);
          if (valEl) valEl.textContent = text;
          setSliderAriaValue('rng-sos-' + k, text);
          const dirty = SOS_DIRTY_MAP[k] ? SOS_DIRTY_MAP[k]() : null;
          if (dirty) scheduleAvatarUpdate(dirty);
          if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
        };
        if (rng) rng.addEventListener('input', (e) => applySos(parseFloat(e.target.value), true));
        bindNumericSliderPair(num, cfg, applySos, () => cfg.numFmt(state.sos[k]));
        if (resetBtn) resetBtn.addEventListener('click', () => applySos(DEFAULT_SOS[k], true, true));
      });

      const btnResetSos = document.getElementById('btn-reset-sos');
      if (btnResetSos) {
        btnResetSos.addEventListener('click', () => {
          if (window.__AFHistory) window.__AFHistory.record('Reset SoS');
          state.sos = { ...DEFAULT_SOS };
          syncControlsFromState();
          rebuildAvatarGeometry();
          if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
        });
      }

      document.getElementById('btn-reset-morphs').addEventListener('click', () => {
        if (window.__AFHistory) window.__AFHistory.record('Reset Proportions');
        const preset = SPECIES_PRESETS[state.activeSpecies];
        const targetMorphs = (preset && preset.morphs) ? preset.morphs : DEFAULT_MORPHS;
        ['height', 'torso', 'shoulders', 'muzzle', 'ears', 'limbs', 'tail', 'wings'].forEach(m => {
          state.morphs[m] = typeof targetMorphs[m] === 'number' ? targetMorphs[m] : DEFAULT_MORPHS[m];
        });
        state.coreSliders = {};
        syncControlsFromState();
        if (window.AFStudioLoader) window.AFStudioLoader.applyLiveSliders();
        else rebuildAvatarGeometry();
        if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
        showToast('📐 Reset proportions to species default', {
          actionLabel: 'Undo',
          onAction: () => { if (window.__AFHistory) window.__AFHistory.undo(); }
        });
      });

      ['primary', 'secondary', 'accent', 'glow', 'claws'].forEach(k => {
        document.getElementById('col-' + k).addEventListener('input', (e) => {
          if (window.__AFHistory) window.__AFHistory.scheduleGesture(`Color ${k}`);
          state.colors[k] = e.target.value;
          document.getElementById('hex-' + k).textContent = e.target.value.toUpperCase();
          scheduleAvatarUpdate({ materials: true, coatColors: true, colors: [k] });
          if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
        });
      });

      document.getElementById('sel-finish').addEventListener('change', (e) => {
        if (window.__AFHistory) window.__AFHistory.record(`Finish: ${e.target.value}`);
        state.colors.finish = e.target.value;
        updateMaterialsFromState();
        rebuildShellFur();
        if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
      });

      document.getElementById('sel-lighting').addEventListener('change', (e) => {
        applyLightingPreset(e.target.value);
      });

      document.getElementById('btn-randomize').addEventListener('click', () => {
        if (window.__AFHistory) window.__AFHistory.record('Hybridize Species');
        const pickRandom = (slot) => {
          const list = PART_CATALOG.filter(p => p.slot === slot && !p.isToggleAccessory && (!p.adultOnly || state.adultContentEnabled));
          return list[Math.floor(Math.random() * list.length)].id;
        };
        const bases = ['max', 'maxine', 'maxwell', 'bara'];
        state.baseBody = bases[Math.floor(Math.random() * bases.length)];
        state.equipped.head = pickRandom('head');
        state.equipped.ears = pickRandom('ears');
        state.equipped.torso = pickRandom('torso');
        const arm = pickRandom('arm');
        state.equipped.armL = arm;
        state.equipped.armR = state.symmetry ? arm : pickRandom('arm');
        const leg = pickRandom('leg');
        state.equipped.legL = leg;
        state.equipped.legR = state.symmetry ? leg : pickRandom('leg');
        state.equipped.wings = pickRandom('wings');
        state.equipped.tail = pickRandom('tail');

        const randHex = () => '#' + Math.floor(Math.random() * 0xffffff).toString(16).padStart(6, '0');
        state.colors.primary = randHex();
        state.colors.secondary = randHex();
        state.colors.glow = randHex();

        updateBaseBodyButtons();
        syncControlsFromState();
        rebuildAvatarGeometry();
        renderPartsGrid();
        renderSocketDropzones();
        if (window.__AFAutosave) window.__AFAutosave.scheduleSave();
        showToast('🎲 Generated Custom Hybrid Species!', {
          actionLabel: 'Undo',
          onAction: () => { if (window.__AFHistory) window.__AFHistory.undo(); }
        });
      });

      // Unified Social-VR (VRChat PC / Mobile) & VRM Export Modal + Automated Rank Gate
      let activeExportProfile = 'vrchat-pc';
      let lastCompiledExport = null;

      if (onDemandBabylonPlugins) {
        window.__loadBabylonSerializers = async () => {
          if (typeof BABYLON.GLTF2Export === 'undefined') {
            await ensureBabylonPlugin('serializers');
          }
          return BABYLON.GLTF2Export;
        };
      }

      function rankColorClass(rank) {
        if (rank === 'Excellent') return 'text-emerald-300';
        if (rank === 'Good') return 'text-cyan-300';
        if (rank === 'Medium') return 'text-amber-300';
        return 'text-rose-400';
      }

      function compileAndRenderExportProfile(profile) {
        if (typeof flushPendingAvatarUpdates === 'function') flushPendingAvatarUpdates();
        activeExportProfile = profile;
        const includeAdultRig = hasActiveAdultPelvis();
        const exportHierarchy = includeAdultRig
          ? BONE_HIERARCHY
          : BONE_HIERARCHY.filter(b => !GENITAL_BONE_NAMES.has(b.name));
        const exportPoseMode = (document.getElementById('sel-export-pose') || {}).value || 'bind';
        let compiled;
        try {
          if (exportPoseMode === 'bind') {
            BONE_HIERARCHY.forEach(def => {
              const node = rigNodes[def.name];
              if (!node) return;
              node.rotationQuaternion = null;
              node.rotation.set(0, 0, 0);
            });
            if (rigNodes['Root']) {
              rigNodes['Root'].position.set(0, state.bindRootY || 0, 0);
              rigNodes['Root'].scaling.setAll(state.morphs.height);
            }
            if (rigNodes['Pelvis']) rigNodes['Pelvis'].position.set(0, 1.04, 0);
            BONE_HIERARCHY.forEach(def => { if (rigNodes[def.name]) rigNodes[def.name].computeWorldMatrix(true); });
            if (avatarSkeleton) avatarSkeleton.prepare();
          }
          compiled = AFAvatarPipeline.compileAvatarBinary(
            avatarMeshGroup, rigNodes, exportHierarchy,
            { profile, title: `AnthroForge ${state.activeSpecies || 'Avatar'}`, includeAdultRig }
          );
        } finally {
          updateRigAnimation(state._lastAnimElapsed || 0);
        }
        lastCompiledExport = compiled;
        const report = compiled.report;
        window.__lastExportReport = report;
        const rep = report;
        const st = rep.stats || {};

        document.querySelectorAll('#af-export-profile-tabs .af-exp-tab').forEach(btn => {
          const active = btn.dataset.profile === profile;
          btn.className = active
            ? 'af-exp-tab px-2.5 py-2 rounded-lg text-xs font-semibold bg-amber-500/20 text-amber-200 border border-amber-400/60 text-left'
            : 'af-exp-tab px-2.5 py-2 rounded-lg text-xs font-semibold bg-slate-800/80 text-slate-300 border border-slate-700 text-left hover:border-amber-400/40';
        });

        const pcEl = document.getElementById('af-exp-rank-pc');
        const mobEl = document.getElementById('af-exp-rank-mobile');
        if (pcEl && rep.predicted_rank_pc) {
          pcEl.className = `text-sm font-bold mt-0.5 ${rankColorClass(rep.predicted_rank_pc.overall)}`;
          pcEl.textContent = `${rep.predicted_rank_pc.overall} (Desktop VR)`;
        }
        if (mobEl && rep.predicted_rank_mobile) {
          mobEl.className = `text-sm font-bold mt-0.5 ${rankColorClass(rep.predicted_rank_mobile.overall)}`;
          mobEl.textContent = `${rep.predicted_rank_mobile.overall}${rep.predicted_rank_mobile.visible_by_default ? ' • Visible on Quest' : ' • Hidden on Quest'}`;
        }

        const statsEl = document.getElementById('af-exp-stats');
        if (statsEl) {
          const kb = ((st.file_bytes || 0) / 1024).toFixed(0);
          const cards = [
            ['Skinned Meshes', `${st.skinned_meshes}`],
            ['Triangles', `${(st.triangles || 0).toLocaleString()}`],
            ['Materials', `${st.materials}`],
            ['Humanoid Bones', `${st.humanoid_54_mapped}/54 (${st.bones} total)`],
            ['Head / Body Morphs', `${st.head_morphs} / ${st.body_morphs}`],
            ['Package Size', `${kb} KB${profile === 'vrm' ? ' • ' + st.vrm_spring_bone_groups + ' SpringBones' : ''}`]
          ];
          statsEl.innerHTML = cards.map(([k, v]) =>
            `<div class="rounded bg-slate-900/80 border border-slate-800 p-2"><div class="text-[10px] text-slate-400">${k}</div><div class="text-slate-100 font-semibold mt-0.5">${v}</div></div>`
          ).join('');
        }

        const gateEl = document.getElementById('af-exp-gate');
        const dlBtn = document.getElementById('af-export-download');
        if (gateEl) {
          if (rep.passed) {
            gateEl.className = 'rounded-lg p-2.5 text-xs border border-emerald-500/40 bg-emerald-500/10 text-emerald-200';
            gateEl.textContent = `✅ Automated Export Gate Passed — ${compiled.filename} ready (${st.skinned_meshes} mesh, ${st.humanoid_54_mapped}/54 Humanoid, ${st.head_morphs} head morphs, 0 bone_ prefixes)`;
          } else {
            gateEl.className = 'rounded-lg p-2.5 text-xs border border-rose-500/50 bg-rose-500/15 text-rose-200';
            gateEl.textContent = `⛔ Blocked by Automated Export Gate: ${(rep.blocking_errors || []).join('; ')}`;
          }
        }
        if (dlBtn) {
          dlBtn.disabled = !rep.passed;
          dlBtn.textContent = `Download ${compiled.filename}`;
        }
        return compiled;
      }

      window.__exportAvatarProfile = (profile = 'vrchat-pc', opts = {}) => {
        const compiled = compileAndRenderExportProfile(profile);
        if (opts.download && compiled.report.passed) {
          const blob = new Blob([compiled.buffer], { type: compiled.mimeType });
          const url = URL.createObjectURL(blob);
          const a = document.createElement('a');
          a.href = url;
          a.download = compiled.filename;
          a.click();
          URL.revokeObjectURL(url);
        }
        return compiled;
      };

      document.getElementById('btn-export-glb').addEventListener('click', () => {
        if (typeof BABYLON === 'undefined' || !scene) {
          showToast('⚠️ 3D viewport is unavailable — .GLB export requires WebGL');
          return;
        }
        const modal = document.getElementById('af-export-modal');
        if (modal) modal.classList.remove('hidden');
        compileAndRenderExportProfile(activeExportProfile);
      });

      document.querySelectorAll('#af-export-profile-tabs .af-exp-tab').forEach(btn => {
        btn.addEventListener('click', () => compileAndRenderExportProfile(btn.dataset.profile));
      });

      ['af-export-close', 'af-export-cancel'].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.addEventListener('click', () => {
          const modal = document.getElementById('af-export-modal');
          if (modal) modal.classList.add('hidden');
        });
      });

      const dlBtnEl = document.getElementById('af-export-download');
      if (dlBtnEl) {
        dlBtnEl.addEventListener('click', () => {
          if (!lastCompiledExport || !lastCompiledExport.report.passed) {
            showToast('⛔ Export blocked by automated validation gate');
            return;
          }
          const blob = new Blob([lastCompiledExport.buffer], { type: lastCompiledExport.mimeType });
          const url = URL.createObjectURL(blob);
          const a = document.createElement('a');
          a.href = url;
          a.download = lastCompiledExport.filename;
          a.click();
          URL.revokeObjectURL(url);
          const st = lastCompiledExport.report.stats;
          const statusEl = document.getElementById('status-text');
          if (statusEl) {
            statusEl.textContent = `✅ Exported ${lastCompiledExport.filename} • ${st.skinned_meshes} skinned mesh(es) • ${st.humanoid_54_mapped}/54 Humanoid • ${st.head_morphs} morphs`;
          }
          showToast(`✅ Downloaded validated ${lastCompiledExport.filename}`);
          const modal = document.getElementById('af-export-modal');
          if (modal) modal.classList.add('hidden');
        });
      }

      // Shared canonical Core record (.afchar.json) export via AFRecord / window.AFBuildRecord.
      document.getElementById('btn-export-json').addEventListener('click', () => {
        flushPendingAvatarUpdates();
        if (typeof window.__AFDownloadJson === 'function') {
          window.__AFDownloadJson();
          return;
        }
        const record = window.AFBuildRecord({ step: 1e-4, maxChars: 1000000 });
        const blob = new Blob([JSON.stringify(record, null, 2)], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `anthroforge_${(record.name || 'character').replace(/[^a-z0-9_-]/gi, '_')}.afchar.json`;
        a.click();
        URL.revokeObjectURL(url);
        showToast('💾 Downloaded canonical .afchar.json (Core format)!');
      });

      // Print-ready Manifold CSG .STL export dialog & handler
      const stlBtn = document.getElementById('btn-export-stl');
      if (stlBtn) {
        const stlModal = document.createElement('div');
        stlModal.id = 'stl-export-modal';
        stlModal.style.cssText = 'display:none;position:fixed;inset:0;z-index:60;background:rgba(2,6,23,0.78);align-items:center;justify-content:center;padding:16px;';
        stlModal.innerHTML = `
          <div style="width:100%;max-width:460px;background:#0b1325;border:1px solid rgba(16,185,129,0.4);border-radius:12px;padding:16px;color:#e2e8f0;box-shadow:0 24px 60px rgba(0,0,0,0.6);">
            <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px;">
              <h2 style="font-size:14px;font-weight:700;color:#6ee7b7;margin:0;">Print-Ready .STL Export (Manifold CSG)</h2>
              <button id="stl-modal-close" type="button" style="background:none;border:none;color:#94a3b8;font-size:16px;cursor:pointer;">✕</button>
            </div>
            <div style="display:flex;flex-direction:column;gap:10px;font-size:12px;">
              <label style="display:flex;flex-direction:column;gap:4px;">
                <span style="color:#94a3b8;font-weight:600;">Scale Preset (millimetres)</span>
                <select id="stl-profile-select" style="background:#0f172a;border:1px solid #334155;border-radius:6px;padding:6px 8px;color:#e2e8f0;">
                  <option value="miniature_30mm">30 mm Miniature (Tabletop)</option>
                  <option value="miniature_34mm">34 mm Miniature (Heroic)</option>
                  <option value="wearable">Life-Size / Wearable (mm)</option>
                </select>
              </label>
              <label style="display:flex;flex-direction:column;gap:4px;">
                <span style="color:#94a3b8;font-weight:600;">Pedestal Base (25.4 mm / 1 in)</span>
                <select id="stl-base-select" style="background:#0f172a;border:1px solid #334155;border-radius:6px;padding:6px 8px;color:#e2e8f0;">
                  <option value="fused">Fused 25.4 mm Base (Single Solid)</option>
                  <option value="separate">Separate 25.4 mm Base (2 Watertight STLs)</option>
                  <option value="none">No Base (Character Only)</option>
                </select>
              </label>
              <label style="display:flex;align-items:center;gap:8px;cursor:pointer;padding:6px 8px;background:#0f172a;border:1px solid #334155;border-radius:6px;">
                <input id="stl-strength-toggle" type="checkbox" />
                <span><strong>Strength Pass</strong> (explicitly thicken thin walls &amp; log modified regions)</span>
              </label>
              <div id="stl-qa-output" style="background:#060a12;border:1px solid #1e293b;border-radius:8px;padding:10px;font-family:'JetBrains Mono',monospace;font-size:11px;line-height:1.45;white-space:pre-wrap;max-height:185px;overflow-y:auto;color:#cbd5e1;">
                Ready — click <strong>Fuse &amp; Download .STL</strong> to cap ribbons, run Manifold CSG union, and inspect print QA.
              </div>
              <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:4px;">
                <button id="stl-btn-check" type="button" style="padding:7px 12px;border-radius:6px;font-size:12px;font-weight:600;background:#1e293b;color:#e2e8f0;border:1px solid #475569;cursor:pointer;">Run Print QA</button>
                <button id="stl-btn-download" type="button" style="padding:7px 14px;border-radius:6px;font-size:12px;font-weight:700;background:#10b981;color:#020617;border:none;cursor:pointer;">Fuse &amp; Download .STL</button>
              </div>
            </div>
          </div>`;
        document.body.appendChild(stlModal);

        const profileSel = document.getElementById('stl-profile-select');
        const baseSel = document.getElementById('stl-base-select');
        const strengthCb = document.getElementById('stl-strength-toggle');
        const qaOut = document.getElementById('stl-qa-output');

        profileSel.addEventListener('change', () => {
          baseSel.value = profileSel.value === 'wearable' ? 'none' : 'fused';
        });
        stlBtn.addEventListener('click', () => { stlModal.style.display = 'flex'; });
        document.getElementById('stl-modal-close').addEventListener('click', () => { stlModal.style.display = 'none'; });

        async function runStlExport(shouldDownload) {
          if (!scene || typeof BABYLON === 'undefined') {
            qaOut.textContent = '⚠️ 3D viewport is unavailable — cannot export .STL.';
            return null;
          }
          if ((typeof BABYLON.STLExport === 'undefined' || typeof AFPrintSTL === 'undefined') && onDemandBabylonPlugins) {
            qaOut.textContent = '⏳ Loading print-ready STL export modules...';
            try {
              await Promise.all([
                ensureBabylonPlugin('serializers'),
                ensureBabylonPlugin('print_stl')
              ]);
            } catch (err) {
              qaOut.textContent = `⛔ Failed to load STL export modules: ${err.message || err}`;
              showToast('⛔ Failed to load STL export modules');
              return null;
            }
          }
          if (typeof BABYLON.STLExport === 'undefined' || typeof AFPrintSTL === 'undefined') {
            qaOut.textContent = onDemandBabylonPlugins
              ? '⚠️ STL export modules failed to initialize; please retry.'
              : '⚠️ BABYLON.STLExport serializer is still loading; please retry.';
            return null;
          }
          qaOut.textContent = '⏳ Capping 22+ ribbon meshes, fusing Manifold CSG solid, and running print QA...';
          try {
            const allMeshes = [...avatarMeshGroup, ...(state.importedGlbMeshes || [])];
            const res = await AFPrintSTL.buildAvatarSTL(BABYLON, scene, allMeshes, {
              profile: profileSel.value,
              baseMode: baseSel.value,
              strengthPass: strengthCb.checked,
              manifoldUrl: './lib/manifold.js',
              fileName: `anthroforge_${(state.activeSpecies || 'avatar').replace(/[^a-z0-9_-]/gi, '_')}_${profileSel.value}`
            });
            window.__lastStlExportReport = res.qa;
            const q = res.qa;
            const lines = [
              `${q.manifold ? '✅ MANIFOLD SOLID' : '⛔ NON-MANIFOLD'} • ${q.components} solid(s) • ${q.triangleCount.toLocaleString()}/${q.triangleCap.toLocaleString()} tris`,
              `Edges: ${q.openBoundaryEdges} open • ${q.nonManifoldEdges} non-manifold • Vol: ${q.volumeMm3.toFixed(1)} mm³`,
              `Size: ${q.dimensionsMm.map(v => v.toFixed(1)).join(' × ')} mm (char H: ${q.characterHeightMm.toFixed(2)} mm)`,
              `Fused ${q.fusedPartCount} parts (${q.cappedMeshCount} ribbons capped) • ${(q.bytes / 1024).toFixed(0)} KB`,
              `Strength pass: ${q.strengthPassApplied ? 'ON (' + q.strengthPassLog.length + ' regions logged)' : 'OFF (no silent edits)'}`
            ];
            if (q.baseQa) {
              lines.push(`Separate Base STL: ${q.baseQa.manifold ? '✅' : '⛔'} ${q.baseQa.dimensionsMm.map(v => v.toFixed(1)).join(' × ')} mm`);
            }
            if (q.strengthPassLog.length) {
              lines.push('Modified regions: ' + q.strengthPassLog.map(r => `${r.region}(+${r.addedThicknessMm}mm)`).join(', '));
            }
            if (q.thinWallWarnings.length) {
              lines.push('⚠️ Thin-wall warnings: ' + q.thinWallWarnings.map(w => `${w.region} ${w.minThicknessMm}mm`).join(', '));
            }
            qaOut.textContent = lines.join('\n');
            const statusEl = document.getElementById('status-text');
            if (shouldDownload && !q.blocked) {
              res.download();
              if (statusEl) statusEl.textContent = `✅ Exported fused .STL (${q.profile}): ${q.triangleCount.toLocaleString()} tris • ${q.components} manifold solid`;
              showToast(`✅ Downloaded watertight ${res.fileName}${res.baseFileName ? ' + ' + res.baseFileName : ''}`);
            } else if (q.blocked) {
              if (statusEl) statusEl.textContent = `⛔ STL blocked by print QA: ${q.errors.join('; ')}`;
              showToast('⛔ STL export blocked — see print QA');
            }
            return res;
          } catch (err) {
            qaOut.textContent = `⛔ STL export error: ${err.message || err}`;
            showToast('⛔ STL export error');
            return null;
          }
        }

        document.getElementById('stl-btn-check').addEventListener('click', () => runStlExport(false));
        document.getElementById('stl-btn-download').addEventListener('click', () => runStlExport(true));
      }
    }

    function initResponsiveDrawersAndMenus() {
      const partsDrawer = document.getElementById('af-parts-panel');
      const inspectorDrawer = document.getElementById('af-controls-panel');
      const partsBtn = document.getElementById('btn-toggle-parts-drawer');
      const inspectorBtn = document.getElementById('btn-toggle-inspector-drawer');

      let partsOpen = window.innerWidth >= 1280;
      let inspectorOpen = window.innerWidth >= 1280;

      function toggleClass(el, cls, flag) {
        if (!el || !el.classList) return;
        if (typeof el.classList.toggle === 'function') el.classList.toggle(cls, !!flag);
        else if (flag && typeof el.classList.add === 'function') el.classList.add(cls);
        else if (!flag && typeof el.classList.remove === 'function') el.classList.remove(cls);
      }
      function setAttr(el, k, v) {
        if (el && typeof el.setAttribute === 'function') el.setAttribute(k, v);
      }

      function syncDrawerButtons() {
        toggleClass(partsDrawer, 'af-drawer-closed', !partsOpen);
        toggleClass(inspectorDrawer, 'af-drawer-closed', !inspectorOpen);
        setAttr(partsBtn, 'aria-expanded', partsOpen ? 'true' : 'false');
        toggleClass(partsBtn, 'af-drawer-toggle-active', partsOpen);
        setAttr(inspectorBtn, 'aria-expanded', inspectorOpen ? 'true' : 'false');
        toggleClass(inspectorBtn, 'af-drawer-toggle-active', inspectorOpen);
      }

      function setDrawerOpen(which, open) {
        const isNarrow = window.innerWidth < 1280;
        if (which === 'parts') {
          partsOpen = !!open;
          if (partsOpen && isNarrow) inspectorOpen = false;
        } else if (which === 'inspector') {
          inspectorOpen = !!open;
          if (inspectorOpen && isNarrow) partsOpen = false;
        }
        syncDrawerButtons();
        if (window.__afScheduleResize) window.__afScheduleResize(true);
      }

      syncDrawerButtons();

      if (partsBtn && typeof partsBtn.addEventListener === 'function') {
        partsBtn.addEventListener('click', () => setDrawerOpen('parts', !partsOpen));
      }
      if (inspectorBtn && typeof inspectorBtn.addEventListener === 'function') {
        inspectorBtn.addEventListener('click', () => setDrawerOpen('inspector', !inspectorOpen));
      }
      document.querySelectorAll('[data-close-drawer]').forEach(btn => {
        btn.addEventListener('click', () => {
          const id = btn.getAttribute('data-close-drawer');
          if (id === 'af-parts-panel') setDrawerOpen('parts', false);
          else if (id === 'af-controls-panel') setDrawerOpen('inspector', false);
        });
      });

      [partsDrawer, inspectorDrawer].forEach(d => {
        if (d && typeof d.addEventListener === 'function') {
          d.addEventListener('transitionend', () => {
            if (window.__afScheduleResize) window.__afScheduleResize();
          });
        }
      });

      if (enableTouchScrollToggle) {
        // Explicit mobile Orbit vs Page Scroll toggle
        const touchModeBtn = document.getElementById('btn-touch-mode');
        state.touchScrollMode = false;
        function applyTouchScrollMode(scrollEnabled) {
          state.touchScrollMode = !!scrollEnabled;
          const cv = document.getElementById('renderCanvas');
          const host = document.getElementById('canvas-container');
          if (cv && cv.style) {
            cv.style.touchAction = state.touchScrollMode ? 'pan-y' : 'none';
            cv.style.pointerEvents = state.touchScrollMode ? 'none' : 'auto';
          }
          if (host && host.style) {
            host.style.touchAction = state.touchScrollMode ? 'pan-y' : 'none';
          }
          if (typeof camera !== 'undefined' && camera && cv) {
            if (state.touchScrollMode) {
              camera.detachControl();
            } else {
              camera.attachControl(cv, true);
            }
          }
          if (touchModeBtn) {
            touchModeBtn.textContent = state.touchScrollMode ? '↕ Scroll' : '🧭 Orbit';
            setAttr(touchModeBtn, 'aria-pressed', state.touchScrollMode ? 'true' : 'false');
            toggleClass(touchModeBtn, 'af-scroll-mode-active', state.touchScrollMode);
          }
        }
        if (touchModeBtn && typeof touchModeBtn.addEventListener === 'function') {
          touchModeBtn.addEventListener('click', () => applyTouchScrollMode(!state.touchScrollMode));
        }
      }

      // Popover menus for narrow screens
      function closeAllMenus(exceptId) {
        document.querySelectorAll('.af-menu-wrap.af-menu-open').forEach(w => {
          if (!exceptId || w.id !== exceptId) toggleClass(w, 'af-menu-open', false);
        });
      }
      document.querySelectorAll('[data-menu-toggle]').forEach(btn => {
        btn.addEventListener('click', (e) => {
          if (e && e.stopPropagation) e.stopPropagation();
          const wrap = document.getElementById(btn.getAttribute('data-menu-toggle'));
          if (!wrap) return;
          const isOpen = wrap.classList && typeof wrap.classList.contains === 'function' && wrap.classList.contains('af-menu-open');
          closeAllMenus(wrap.id);
          toggleClass(wrap, 'af-menu-open', !isOpen);
        });
      });
      document.querySelectorAll('.af-menu-popover button').forEach(item => {
        item.addEventListener('click', () => {
          if (window.innerWidth < 1280) closeAllMenus();
        });
      });
      if (typeof document.addEventListener === 'function') {
        document.addEventListener('click', (e) => {
          if (!e.target || typeof e.target.closest !== 'function' || !e.target.closest('.af-menu-wrap')) closeAllMenus();
        });
        document.addEventListener('keydown', (e) => {
          if (e.key === 'Escape') closeAllMenus();
        });
      }

      let lastTouch = isTouchLayout();
      updateInteractionCopy();
      window.addEventListener('resize', () => {
        const nowTouch = isTouchLayout();
        if (nowTouch !== lastTouch) {
          lastTouch = nowTouch;
          updateInteractionCopy();
          renderPartsGrid();
        }
      });
    }

    const studio = {
      state,
      SPECIES_PRESETS,
      PART_CATALOG,
      BONE_HIERARCHY,
      materials,
      showToast,
      getEngine: () => engine,
      getScene: () => scene,
      getCamera: () => camera,
      getAvatarMeshes: () => avatarMeshGroup,
      scheduleAvatarUpdate,
      flushPendingAvatarUpdates,
      hasPendingAvatarUpdates,
      updateBaseBodyButtons,
      renderPartsGrid,
      renderSocketDropzones,
      syncControlsFromState,
      renderCanonicalSlidersPanel,
      updateBodyPlanButtons,
      setBodyPlan,
      setLegStyle,
      rebuildAvatarGeometry,
      rebuildAvatarSlots,
      applySpeciesPreset,
      equipPart,
      selectBoneInUI,
      setBoneManualOffset,
      applyHandCurlSliders,
      solveLegIK,
      computeLegMetrics,
      updateRotationGizmoAttachment,
      importExternalGlbFile,
      handleImportedFile,
      clearImportedGlbPreview,
      clearExternalGlbModel,
      updateExternalModelVisibility,
      getScene: () => scene,
      getAvatarRoot: () => rigNodes['Root'] || null,
      ensureBabylonPlugin
    };

    window.addEventListener('DOMContentLoaded', () => {
      initResponsiveDrawersAndMenus();
      ensureSculptController();
      syncAdultContentUI();
      initBoneInspectorUI();
      updateBaseBodyButtons();
      renderPartsGrid();
      renderSocketDropzones();
      syncControlsFromState();
      bindUIEvents();
      initBabylon();
      if (typeof opts.onDomReady === 'function') opts.onDomReady(studio);
      if (window.__afScheduleResize) window.__afScheduleResize(true);
    });

    return studio;
  }

  const api = {
    createStudio
  };
  global.AFStudio = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
