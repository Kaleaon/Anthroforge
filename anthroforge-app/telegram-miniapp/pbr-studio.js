/* DEPRECATED LEGACY MODULE — DO NOT EDIT FOR LIVE WEB STUDIOS
 *
 * Live web Studios (anthroforge-app/telegram-miniapp/index.html and
 * anthroforge-v2/anthroforge_3d_pro_v2.html) load `pbr_studio.js` (AFPBRStudio),
 * which owns IEC 61966-2-1 vertex color linearization, facial PBR slots, and
 * ShellFur management. This file (`pbr-studio.js` / `library/materials/studio_pbr.js`)
 * is retained only for legacy unit-test compatibility.
 *
 * AnthroForge Unified Studio PBR & Budgeted Skinned Fur Runtime (v1)
 *
 * Canonical sources:
 * - anthroforge-app/library/materials/materials.json (promoted from MATERIALS.md + FUR_SHADING.md §6)
 * - anthroforge-app/library/fur/budgets.json (FUR_BUDGETS.md §3-5)
 * - anthroforge-v2/fur-craft/a14-shortfur/SHORT_FUR.md (directional pelt maps + Charlie sheen)
 * - anthroforge-v2/materials-lab/scripts/gen_iris.py (equirectangular radial-fibre iris layout)
 *
 * Runs 100% offline (zero external HDR/ENV/image fetches) across Desktop Studio,
 * Telegram Mini App WebViews, and headless Node/Playwright test harnesses.
 */
(function (global) {
  'use strict';

  var STARTER_AVATAR_SLOTS = [
    'skin_smooth',
    'skin_furred_base',
    'nose_leather',
    'teeth_enamel',
    'claw_keratin',
    'eye',
    'tongue_mouth',
    'scar_tissue'
  ];

  var MATERIALS_MANIFEST = {
    format: 'anthroforge.materials',
    version: 1,
    starter_avatar_slots: STARTER_AVATAR_SLOTS,
    records: {
      skin_smooth: {
        id: 'skin_smooth',
        display_name: 'Skin — Smooth (bare)',
        category: 'skin',
        srgb_default: '#a9745a',
        srgb_low: '#6e4630',
        srgb_high: '#dfae8d',
        metallic: 0.0,
        roughness: 0.55,
        roughness_low: 0.45,
        roughness_high: 0.65,
        ior: 1.40,
        specular_level: 0.50,
        coat_weight: 0.0,
        coat_roughness: 0.40,
        sheen_weight: 0.0,
        sheen_roughness: 0.50,
        anisotropy: 0.0,
        normal_strength: 0.15
      },
      skin_furred_base: {
        id: 'skin_furred_base',
        display_name: 'Skin — Furred Base (undercoat surface)',
        category: 'skin',
        srgb_default: '#6b4c33',
        srgb_low: '#3d2c20',
        srgb_high: '#a3805c',
        metallic: 0.0,
        roughness: 0.88,
        short_fur_pelt_roughness: 0.58,
        ior: 1.45,
        specular_level: 0.35,
        coat_weight: 0.0,
        coat_roughness: 0.40,
        sheen_weight: 0.60,
        sheen_roughness: 0.55,
        sheen_color_linear: [0.18, 0.14, 0.10],
        anisotropy: 0.30,
        anisotropy_rotation: 1.5708,
        normal_strength: 0.40
      },
      nose_leather: {
        id: 'nose_leather',
        display_name: 'Nose Leather',
        category: 'keratin_surface',
        srgb_default: '#3a2a26',
        srgb_low: '#241c1a',
        srgb_high: '#6b4443',
        metallic: 0.0,
        roughness: 0.32,
        roughness_low: 0.25,
        roughness_high: 0.42,
        ior: 1.42,
        specular_level: 0.60,
        coat_weight: 0.25,
        coat_roughness: 0.25,
        sheen_weight: 0.0,
        sheen_roughness: 0.50,
        anisotropy: 0.0,
        normal_strength: 0.60
      },
      teeth_enamel: {
        id: 'teeth_enamel',
        display_name: 'Teeth — Enamel & Crown',
        category: 'hard_tissue',
        srgb_default: '#e9e1cd',
        srgb_low: '#cdbb96',
        srgb_high: '#f6f1e2',
        metallic: 0.0,
        roughness: 0.22,
        roughness_low: 0.15,
        roughness_high: 0.32,
        ior: 1.63,
        specular_level: 0.50,
        coat_weight: 0.15,
        coat_roughness: 0.15,
        sheen_weight: 0.0,
        sheen_roughness: 0.50,
        anisotropy: 0.0,
        normal_strength: 0.05
      },
      claw_keratin: {
        id: 'claw_keratin',
        display_name: 'Claw / Keratin',
        category: 'keratin_surface',
        srgb_default: '#4a3f33',
        srgb_low: '#2e2920',
        srgb_high: '#c9b894',
        metallic: 0.0,
        roughness: 0.45,
        roughness_low: 0.35,
        roughness_high: 0.55,
        ior: 1.55,
        specular_level: 0.50,
        coat_weight: 0.0,
        coat_roughness: 0.40,
        sheen_weight: 0.0,
        sheen_roughness: 0.50,
        anisotropy: 0.45,
        anisotropy_rotation: 1.5708,
        normal_strength: 0.25
      },
      eye: {
        id: 'eye',
        display_name: 'Eye — Cornea + Iris (composite)',
        category: 'composite',
        layers: {
          iris_sclera_ball: {
            role: 'iris_sclera_ball',
            srgb_default: '#d9a441',
            metallic: 0.0,
            roughness: 0.12,
            ior: 1.40,
            coat_weight: 0.60,
            coat_roughness: 0.08
          },
          cornea_shell: {
            role: 'cornea_shell',
            srgb_default: '#ffffff',
            radius_multiplier: 1.045,
            metallic: 0.0,
            roughness: 0.04,
            ior: 1.376,
            transmission_weight: 1.0,
            thickness_mm: 0.6
          }
        }
      },
      tongue_mouth: {
        id: 'tongue_mouth',
        display_name: 'Tongue & Mouth Interior',
        category: 'mucosa',
        srgb_default: '#b85c68',
        srgb_low: '#8e4250',
        srgb_high: '#dd939b',
        metallic: 0.0,
        roughness: 0.20,
        roughness_low: 0.15,
        roughness_high: 0.28,
        ior: 1.38,
        specular_level: 0.55,
        coat_weight: 0.45,
        coat_roughness: 0.12,
        sheen_weight: 0.0,
        sheen_roughness: 0.50,
        anisotropy: 0.0,
        normal_strength: 0.30
      },
      scar_tissue: {
        id: 'scar_tissue',
        display_name: 'Scar Tissue',
        category: 'skin_variant',
        srgb_default: '#c39a83',
        metallic: 0.0,
        roughness: 0.38,
        roughness_low: 0.30,
        roughness_high: 0.48,
        ior: 1.42,
        specular_level: 0.50,
        coat_weight: 0.0,
        coat_roughness: 0.40,
        sheen_weight: 0.15,
        sheen_roughness: 0.60,
        anisotropy: 0.0,
        normal_strength: 0.35
      },
      fur_card: {
        id: 'fur_card',
        display_name: 'Fur Card / Shell Coat (alpha-masked strand layer)',
        category: 'fur',
        srgb_default: '#7a5838',
        metallic: 0.0,
        roughness: 0.46,
        roughness_low: 0.32,
        roughness_high: 0.62,
        ior: 1.55,
        specular_level: 0.46,
        coat_weight: 0.0,
        coat_roughness: 0.30,
        sheen_weight: 0.35,
        sheen_roughness: 0.55,
        sheen_color_linear: [0.18, 0.14, 0.10],
        anisotropy: 0.72,
        anisotropy_rotation: 1.5708,
        alpha_mode: 'MASK',
        alpha_cutoff: 0.45,
        double_sided: false,
        normal_strength: 0.85
      }
    }
  };

  var FUR_BUDGETS = {
    format: 'anthroforge.fur_budgets',
    version: 1,
    platforms: {
      desktop_glb: {
        whole_character_tris_max: 150000,
        fur_lod0_tris_max: 48000,
        fur_draw_calls_max: 3,
        shell_layers_max: 8,
        default_shell_layers: 6
      },
      webgl_mobile: {
        tiers: {
          high: { whole_character_tris_max: 60000, fur_lod0_tris_max: 24000, fur_draw_calls_max: 1, shells: 'off' },
          low: { whole_character_tris_max: 25000, fur_lod1_tris_max: 12000, fur_draw_calls_max: 1, shells: 'off' }
        }
      }
    }
  };

  // =========================================================================
  // 1. Exact IEC 61966-2-1 sRGB <-> Linear Conversions & Palette Derivations
  // =========================================================================

  function clamp01(v) {
    return v < 0 ? 0 : (v > 1 ? 1 : v);
  }

  function srgbChannelToLinear(c) {
    var v = clamp01(Number(c) || 0);
    return v <= 0.04045 ? (v / 12.92) : Math.pow((v + 0.055) / 1.055, 2.4);
  }

  function linearChannelToSrgb(c) {
    var v = clamp01(Number(c) || 0);
    return v <= 0.0031308 ? (v * 12.92) : (1.055 * Math.pow(v, 1.0 / 2.4) - 0.055);
  }

  function parseSrgbHex(hex) {
    var s = String(hex || '#808080').trim();
    if (s.charAt(0) === '#') s = s.slice(1);
    if (s.length === 3) {
      s = s.charAt(0) + s.charAt(0) + s.charAt(1) + s.charAt(1) + s.charAt(2) + s.charAt(2);
    }
    if (!/^[0-9a-fA-F]{6}$/.test(s)) {
      return { r: 0.5, g: 0.5, b: 0.5 };
    }
    return {
      r: parseInt(s.slice(0, 2), 16) / 255.0,
      g: parseInt(s.slice(2, 4), 16) / 255.0,
      b: parseInt(s.slice(4, 6), 16) / 255.0
    };
  }

  function formatSrgbHex(r, g, b) {
    function byteHex(x) {
      var n = Math.round(clamp01(x) * 255);
      return (n < 16 ? '0' : '') + n.toString(16);
    }
    return '#' + byteHex(r) + byteHex(g) + byteHex(b);
  }

  function srgbHexToLinearRGB(hex) {
    var srgb = parseSrgbHex(hex);
    return {
      r: srgbChannelToLinear(srgb.r),
      g: srgbChannelToLinear(srgb.g),
      b: srgbChannelToLinear(srgb.b)
    };
  }

  function srgbColorToLinearColor3(BABYLON, c3) {
    return new BABYLON.Color3(
      srgbChannelToLinear(c3.r),
      srgbChannelToLinear(c3.g),
      srgbChannelToLinear(c3.b)
    );
  }

  function srgbHexToLinearColor3(BABYLON, hex) {
    var lin = srgbHexToLinearRGB(hex);
    return new BABYLON.Color3(lin.r, lin.g, lin.b);
  }

  function rgbToHsl(r, g, b) {
    var max = Math.max(r, g, b), min = Math.min(r, g, b);
    var h = 0, s = 0, l = (max + min) * 0.5;
    if (max !== min) {
      var d = max - min;
      s = l > 0.5 ? d / (2.0 - max - min) : d / (max + min);
      if (max === r) h = (g - b) / d + (g < b ? 6 : 0);
      else if (max === g) h = (b - r) / d + 2;
      else h = (r - g) / d + 4;
      h /= 6.0;
    }
    return { h: h, s: s, l: l };
  }

  function hslToRgb(h, s, l) {
    if (s === 0) return { r: l, g: l, b: l };
    function hue2rgb(p, q, t) {
      if (t < 0) t += 1;
      if (t > 1) t -= 1;
      if (t < 1 / 6) return p + (q - p) * 6 * t;
      if (t < 1 / 2) return q;
      if (t < 2 / 3) return p + (q - p) * (2 / 3 - t) * 6;
      return p;
    }
    var q = l < 0.5 ? l * (1 + s) : l + s - l * s;
    var p = 2 * l - q;
    return {
      r: hue2rgb(p, q, h + 1 / 3),
      g: hue2rgb(p, q, h),
      b: hue2rgb(p, q, h - 1 / 3)
    };
  }

  // MATERIALS.md §3.8: raise lightness ~15%, cut saturation ~35%.
  function deriveScarHex(hostSkinHex) {
    var rgb = parseSrgbHex(hostSkinHex || '#a9745a');
    var hsl = rgbToHsl(rgb.r, rgb.g, rgb.b);
    var l2 = Math.min(0.92, hsl.l * 1.15 + 0.03);
    var s2 = hsl.s * 0.65;
    var out = hslToRgb(hsl.h, s2, l2);
    return formatSrgbHex(out.r, out.g, out.b);
  }

  // FUR_SHADING.md §6.1: desaturate tip colour ~25%, scale to ~0.35 * weight linear luminance, never pure white.
  function deriveSheenLinearRGB(tipHex, weight) {
    var rgb = parseSrgbHex(tipHex || '#7a5838');
    var hsl = rgbToHsl(rgb.r, rgb.g, rgb.b);
    var desat = hslToRgb(hsl.h, hsl.s * 0.75, Math.min(0.78, Math.max(0.32, hsl.l)));
    var linR = srgbChannelToLinear(desat.r);
    var linG = srgbChannelToLinear(desat.g);
    var linB = srgbChannelToLinear(desat.b);
    var lum = 0.2126 * linR + 0.7152 * linG + 0.0722 * linB;
    var targetLum = 0.36 * clamp01(weight === undefined ? 0.6 : weight);
    var scale = lum > 1e-4 ? (targetLum / lum) : targetLum;
    return {
      r: Math.min(0.45, Math.max(0.03, linR * scale)),
      g: Math.min(0.42, Math.max(0.025, linG * scale)),
      b: Math.min(0.38, Math.max(0.02, linB * scale))
    };
  }

  // =========================================================================
  // 2. Platform Fur Budget Detection (budgets.json)
  // =========================================================================

  function detectFurPlatformTier(options) {
    var opts = options || {};
    var forced = opts.forcePlatform || opts.platform || null;
    if (!forced && typeof global !== 'undefined' && global.location && global.location.search) {
      try {
        var params = new URLSearchParams(global.location.search);
        var q = params.get('furTier') || params.get('platform');
        if (q === 'mobile' || q === 'webgl_mobile' || q === 'low') forced = 'webgl_mobile';
        else if (q === 'desktop' || q === 'desktop_glb') forced = 'desktop_glb';
      } catch (_e) { /* ignore */ }
    }

    var isMobile = false;
    if (forced) {
      isMobile = (forced === 'webgl_mobile' || forced === 'mobile');
    } else if (typeof opts.isMobile === 'boolean') {
      isMobile = opts.isMobile;
    } else if (typeof global !== 'undefined' && global.innerWidth) {
      var narrow = global.innerWidth <= 900;
      var tgMobile = !!(global.Telegram && global.Telegram.WebApp &&
        /android|ios/i.test(String(global.Telegram.WebApp.platform || '')));
      var coarse = false;
      try {
        coarse = !!(global.matchMedia && global.matchMedia('(pointer: coarse)').matches && global.innerWidth <= 1024);
      } catch (_e2) { /* ignore */ }
      isMobile = narrow || tgMobile || coarse;
    }

    if (isMobile) {
      var mobCap = FUR_BUDGETS.platforms.webgl_mobile.tiers.low;
      return {
        platform: 'webgl_mobile',
        tier: 'mobile',
        shellsEnabled: false,
        shellLayers: 0,
        shellLayersMax: 0,
        maxFurDrawCalls: mobCap.fur_draw_calls_max
      };
    }

    var deskCap = FUR_BUDGETS.platforms.desktop_glb;
    var reqLayers = typeof opts.shellLayers === 'number' ? opts.shellLayers : deskCap.default_shell_layers;
    var clampedLayers = Math.max(1, Math.min(deskCap.shell_layers_max, Math.round(reqLayers)));
    return {
      platform: 'desktop_glb',
      tier: 'desktop',
      shellsEnabled: true,
      shellLayers: clampedLayers,
      shellLayersMax: deskCap.shell_layers_max,
      maxFurDrawCalls: deskCap.fur_draw_calls_max
    };
  }

  // =========================================================================
  // 3. Deterministic Offline Procedural Textures & Studio IBL Cubemap
  // =========================================================================

  function makePrng(seed) {
    var state = (seed >>> 0) || 0x2f6e2b1;
    return function () {
      state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
      return state / 4294967296.0;
    };
  }

  function hash2D(ix, iy, seed) {
    var h = (Math.imul(ix | 0, 374761393) + Math.imul(iy | 0, 668265263) + (seed | 0)) | 0;
    h = Math.imul(h ^ (h >>> 13), 1274126177);
    return ((h ^ (h >>> 16)) >>> 0) / 4294967296.0;
  }

  function valueNoiseTileable(x, y, periodX, periodY, seed) {
    var px = ((x % periodX) + periodX) % periodX;
    var py = ((y % periodY) + periodY) % periodY;
    var ix0 = Math.floor(px), iy0 = Math.floor(py);
    var fx = px - ix0, fy = py - iy0;
    var ix1 = (ix0 + 1) % periodX;
    var iy1 = (iy0 + 1) % periodY;
    var ux = fx * fx * (3 - 2 * fx);
    var uy = fy * fy * (3 - 2 * fy);
    var n00 = hash2D(ix0, iy0, seed);
    var n10 = hash2D(ix1, iy0, seed);
    var n01 = hash2D(ix0, iy1, seed);
    var n11 = hash2D(ix1, iy1, seed);
    var nx0 = n00 + (n10 - n00) * ux;
    var nx1 = n01 + (n11 - n01) * ux;
    return nx0 + (nx1 - nx0) * uy;
  }

  function sampleStudioSkyLinear(dx, dy, dz) {
    var invLen = 1.0 / (Math.sqrt(dx * dx + dy * dy + dz * dz) || 1.0);
    var x = dx * invLen, y = dy * invLen, z = dz * invLen;

    // Neutral studio gradient: soft cool zenith, warm bounce horizon, dark studio floor
    var upT = clamp01(y * 0.5 + 0.5);
    var r = 0.045 + 0.20 * Math.pow(upT, 1.35);
    var g = 0.050 + 0.23 * Math.pow(upT, 1.25);
    var b = 0.068 + 0.30 * Math.pow(upT, 1.10);

    // Warm key softbox (+X, +Y, +Z front-right-top)
    var keyDot = Math.max(0, x * 0.53 + y * 0.66 + z * 0.53);
    var keySoft = Math.pow(keyDot, 6.0) * 0.72 + Math.pow(keyDot, 42.0) * 1.65;
    r += keySoft * 1.00;
    g += keySoft * 0.93;
    b += keySoft * 0.84;

    // Cool fill card (-X, +Y, +Z front-left)
    var fillDot = Math.max(0, -x * 0.68 + y * 0.38 + z * 0.62);
    var fillSoft = Math.pow(fillDot, 5.0) * 0.38;
    r += fillSoft * 0.72;
    g += fillSoft * 0.84;
    b += fillSoft * 1.05;

    // Crisp rim strip (-Z, +Y back-top)
    var rimDot = Math.max(0, x * 0.18 + y * 0.60 - z * 0.78);
    var rimSoft = Math.pow(rimDot, 10.0) * 0.55 + Math.pow(rimDot, 48.0) * 0.90;
    r += rimSoft * 0.85;
    g += rimSoft * 0.90;
    b += rimSoft * 1.00;

    // Subtle warm floor bounce
    var bounceDot = Math.max(0, -y);
    r += bounceDot * 0.05;
    g += bounceDot * 0.042;
    b += bounceDot * 0.038;

    return { r: r, g: g, b: b };
  }

  function cubeFaceDirection(faceIdx, u, v) {
    // Babylon RawCubeTexture face order: +X, -X, +Y, -Y, +Z, -Z; u,v in [-1, 1]
    switch (faceIdx) {
      case 0: return { x: 1, y: -v, z: -u };
      case 1: return { x: -1, y: -v, z: u };
      case 2: return { x: u, y: 1, z: v };
      case 3: return { x: u, y: -1, z: -v };
      case 4: return { x: u, y: -v, z: 1 };
      default: return { x: -u, y: -v, z: -1 };
    }
  }

  function createProceduralStudioEnvironment(BABYLON, scene) {
    if (scene.__afStudioEnvTexture) return scene.__afStudioEnvTexture;

    var size = 64;
    var faces = [];
    for (var f = 0; f < 6; f++) {
      var data = new Uint8Array(size * size * 4);
      var p = 0;
      for (var py = 0; py < size; py++) {
        var v = ((py + 0.5) / size) * 2.0 - 1.0;
        for (var px = 0; px < size; px++) {
          var u = ((px + 0.5) / size) * 2.0 - 1.0;
          var dir = cubeFaceDirection(f, u, v);
          var rad = sampleStudioSkyLinear(dir.x, dir.y, dir.z);
          // Compress gentle HDR peak into sRGB cubemap texels while preserving crisp specular catchlights
          var mappedR = rad.r / (1.0 + rad.r * 0.32);
          var mappedG = rad.g / (1.0 + rad.g * 0.32);
          var mappedB = rad.b / (1.0 + rad.b * 0.32);
          data[p++] = Math.round(clamp01(linearChannelToSrgb(mappedR)) * 255);
          data[p++] = Math.round(clamp01(linearChannelToSrgb(mappedG)) * 255);
          data[p++] = Math.round(clamp01(linearChannelToSrgb(mappedB)) * 255);
          data[p++] = 255;
        }
      }
      faces.push(data);
    }

    var engine = scene.getEngine();
    var envTex;
    if (engine && engine._gl) {
      envTex = new BABYLON.RawCubeTexture(
        scene,
        faces,
        size,
        BABYLON.Engine.TEXTUREFORMAT_RGBA,
        BABYLON.Engine.TEXTURETYPE_UNSIGNED_INT,
        true,
        false,
        BABYLON.Texture.TRILINEAR_SAMPLINGMODE
      );
      envTex.coordinatesMode = BABYLON.Texture.CUBIC_MODE;
    } else {
      // Headless NullEngine fallback (no WebGL context): equirectangular reflection RawTexture
      envTex = BABYLON.RawTexture.CreateRGBATexture(
        faces[4],
        size,
        size,
        scene,
        true,
        false,
        BABYLON.Texture.TRILINEAR_SAMPLINGMODE
      );
      envTex.coordinatesMode = BABYLON.Texture.FIXED_EQUIRECTANGULAR_MODE;
    }
    envTex.name = 'afProceduralStudioEnv';
    envTex.gammaSpace = true;

    if (BABYLON.SphericalHarmonics && BABYLON.SphericalPolynomial) {
      var sh = new BABYLON.SphericalHarmonics();
      sh.addLight(new BABYLON.Vector3(0.53, 0.66, 0.53).normalize(), new BABYLON.Color3(0.96, 0.90, 0.82), 0.78);
      sh.addLight(new BABYLON.Vector3(-0.68, 0.38, 0.62).normalize(), new BABYLON.Color3(0.58, 0.68, 0.88), 0.46);
      sh.addLight(new BABYLON.Vector3(0.18, 0.60, -0.78).normalize(), new BABYLON.Color3(0.68, 0.74, 0.88), 0.48);
      sh.addLight(new BABYLON.Vector3(0.0, 1.0, 0.0), new BABYLON.Color3(0.46, 0.50, 0.62), 0.44);
      sh.addLight(new BABYLON.Vector3(0.0, -1.0, 0.0), new BABYLON.Color3(0.28, 0.23, 0.20), 0.28);
      sh.convertIncidentRadianceToIrradiance();
      sh.preScaleForRendering();
      var sp = BABYLON.SphericalPolynomial.FromHarmonics(sh);
      envTex.sphericalPolynomial = sp;
      if (envTex._texture) {
        envTex._texture._sphericalPolynomial = sp;
        envTex._texture._sphericalPolynomialComputed = true;
      }
    }

    if (engine && engine._gl && BABYLON.HDRFiltering && engine._features && engine._features.allowTexturePrefiltering) {
      try {
        var hdrFilter = new BABYLON.HDRFiltering(engine);
        hdrFilter.prefilter(envTex).then(function () {
          envTex.sphericalPolynomial = envTex.sphericalPolynomial || (envTex._texture && envTex._texture._sphericalPolynomial);
          if (BABYLON.Constants && scene.markAllMaterialsAsDirty) {
            scene.markAllMaterialsAsDirty(BABYLON.Constants.MATERIAL_TextureDirtyFlag);
          }
        }).catch(function () { /* keep hardware mipmaps */ });
      } catch (_pfErr) { /* keep hardware mipmaps */ }
    }

    scene.environmentTexture = envTex;
    scene.environmentIntensity = 1.02;
    scene.__afStudioEnvTexture = envTex;
    return envTex;
  }

  function getTextureCache(scene) {
    if (!scene.__afPbrTexCache) scene.__afPbrTexCache = {};
    return scene.__afPbrTexCache;
  }

  function makeRawRgbaTexture(BABYLON, scene, name, data, width, height, gammaSpace, samplingMode) {
    var tex = BABYLON.RawTexture.CreateRGBATexture(
      data,
      width,
      height,
      scene,
      true,
      false,
      samplingMode || BABYLON.Texture.TRILINEAR_SAMPLINGMODE
    );
    tex.name = name;
    tex.gammaSpace = !!gammaSpace;
    tex.wrapU = BABYLON.Texture.WRAP_ADDRESSMODE;
    tex.wrapV = BABYLON.Texture.WRAP_ADDRESSMODE;
    return tex;
  }

  function sobelNormalRgbaFromHeight(heightField, width, height, strength) {
    var out = new Uint8Array(width * height * 4);
    var p = 0;
    for (var y = 0; y < height; y++) {
      var ym = (y - 1 + height) % height;
      var yp = (y + 1) % height;
      for (var x = 0; x < width; x++) {
        var xm = (x - 1 + width) % width;
        var xp = (x + 1) % width;
        var tl = heightField[ym * width + xm];
        var tc = heightField[ym * width + x];
        var tr = heightField[ym * width + xp];
        var ml = heightField[y * width + xm];
        var mr = heightField[y * width + xp];
        var bl = heightField[yp * width + xm];
        var bc = heightField[yp * width + x];
        var br = heightField[yp * width + xp];

        var dx = (tr + 2.0 * mr + br) - (tl + 2.0 * ml + bl);
        var dy = (bl + 2.0 * bc + br) - (tl + 2.0 * tc + tr);
        var nx = -dx * strength;
        var ny = -dy * strength;
        var nz = 1.0;
        var inv = 1.0 / Math.sqrt(nx * nx + ny * ny + nz * nz);
        out[p++] = Math.round((nx * inv * 0.5 + 0.5) * 255);
        out[p++] = Math.round((ny * inv * 0.5 + 0.5) * 255);
        out[p++] = Math.round((nz * inv * 0.5 + 0.5) * 255);
        out[p++] = 255;
      }
    }
    return out;
  }

  // SHORT_FUR.md T3: Directional hair-stroke pelt maps (albedo micro-variation, normal strength 0.40, roughness 0.50-0.65)
  function getShortFurPeltTextures(BABYLON, scene) {
    var cache = getTextureCache(scene);
    if (cache.shortFurPelt) return cache.shortFurPelt;

    var W = 128, H = 128;
    var heights = new Float32Array(W * H);
    var albedoData = new Uint8Array(W * H * 4);
    var ormData = new Uint8Array(W * H * 4);
    var flowData = new Uint8Array(W * H * 4);

    // Anisotropic V-stretched multi-octave hair strokes (high frequency across U, elongated along V)
    for (var y = 0; y < H; y++) {
      for (var x = 0; x < W; x++) {
        var u = x / W, v = y / H;
        var fine = valueNoiseTileable(u * 64.0, v * 8.0, 64, 8, 101);
        var mid = valueNoiseTileable(u * 32.0, v * 4.0, 32, 4, 211);
        var clump = valueNoiseTileable(u * 12.0, v * 3.0, 12, 3, 307);
        var h = fine * 0.52 + mid * 0.33 + clump * 0.15;
        heights[y * W + x] = h;

        var idx = (y * W + x) * 4;
        // Subtle 0.88..1.00 guard-hair brightness variation so COLOR_0 hue stays accurate
        var shade = 0.89 + 0.11 * h;
        var sByte = Math.round(clamp01(shade) * 255);
        albedoData[idx] = sByte;
        albedoData[idx + 1] = sByte;
        albedoData[idx + 2] = sByte;
        albedoData[idx + 3] = 255;

        // glTF ORM: R = AO, G = roughness in [0.50, 0.65] (SHORT_FUR.md §2.3), B = metallic 0.0
        var ao = 0.86 + 0.14 * clump;
        var rough = 0.50 + 0.15 * (1.0 - h);
        ormData[idx] = Math.round(clamp01(ao) * 255);
        ormData[idx + 1] = Math.round(clamp01(rough) * 255);
        ormData[idx + 2] = 0;
        ormData[idx + 3] = 255;

        // glTF KHR_materials_anisotropy flow texture: RG = combed direction around (1,0), rotated +PI/2 -> +V strand axis; B = strength
        var combAngle = (clump - 0.5) * 0.26;
        var fdx = Math.cos(combAngle);
        var fdy = Math.sin(combAngle);
        flowData[idx] = Math.round((fdx * 0.5 + 0.5) * 255);
        flowData[idx + 1] = Math.round((fdy * 0.5 + 0.5) * 255);
        flowData[idx + 2] = Math.round(clamp01(0.82 + 0.18 * h) * 255);
        flowData[idx + 3] = 255;
      }
    }

    var normalData = sobelNormalRgbaFromHeight(heights, W, H, 1.55);
    var albedoTex = makeRawRgbaTexture(BABYLON, scene, 'afShortFurPeltAlbedo', albedoData, W, H, true);
    var normalTex = makeRawRgbaTexture(BABYLON, scene, 'afShortFurPeltNormal', normalData, W, H, false);
    var ormTex = makeRawRgbaTexture(BABYLON, scene, 'afShortFurPeltORM', ormData, W, H, false);
    var flowTex = makeRawRgbaTexture(BABYLON, scene, 'afShortFurPeltFlow', flowData, W, H, false);
    albedoTex.uScale = 5.0; albedoTex.vScale = 5.0;
    normalTex.uScale = 5.0; normalTex.vScale = 5.0;
    normalTex.level = 0.40;
    ormTex.uScale = 5.0; ormTex.vScale = 5.0;
    flowTex.uScale = 5.0; flowTex.vScale = 5.0;

    cache.shortFurPelt = { albedo: albedoTex, normal: normalTex, orm: ormTex, flow: flowTex };
    return cache.shortFurPelt;
  }

  // Polygonal Voronoi crackle grain for wet nose_leather (roughness 0.25..0.42, normal strength 0.60)
  function getNoseLeatherTextures(BABYLON, scene) {
    var cache = getTextureCache(scene);
    if (cache.noseLeather) return cache.noseLeather;

    var W = 96, H = 96, CELLS = 12;
    var rand = makePrng(0x51a7c9);
    var ptsX = new Float32Array(CELLS * CELLS);
    var ptsY = new Float32Array(CELLS * CELLS);
    for (var cy = 0; cy < CELLS; cy++) {
      for (var cx = 0; cx < CELLS; cx++) {
        ptsX[cy * CELLS + cx] = cx + 0.18 + rand() * 0.64;
        ptsY[cy * CELLS + cx] = cy + 0.18 + rand() * 0.64;
      }
    }

    var heights = new Float32Array(W * H);
    var ormData = new Uint8Array(W * H * 4);
    for (var y = 0; y < H; y++) {
      for (var x = 0; x < W; x++) {
        var gx = (x / W) * CELLS, gy = (y / H) * CELLS;
        var baseCx = Math.floor(gx), baseCy = Math.floor(gy);
        var d1 = 99.0, d2 = 99.0;
        for (var oy = -1; oy <= 1; oy++) {
          for (var ox = -1; ox <= 1; ox++) {
            var ncx = ((baseCx + ox) % CELLS + CELLS) % CELLS;
            var ncy = ((baseCy + oy) % CELLS + CELLS) % CELLS;
            var px = ptsX[ncy * CELLS + ncx] + (baseCx + ox - ncx);
            var py = ptsY[ncy * CELLS + ncx] + (baseCy + oy - ncy);
            var dist = Math.sqrt((gx - px) * (gx - px) + (gy - py) * (gy - py));
            if (dist < d1) { d2 = d1; d1 = dist; }
            else if (dist < d2) { d2 = dist; }
          }
        }
        // Polygonal dome with crisp sulcus crackle between pebbles
        var edge = clamp01((d2 - d1) * 3.4);
        var pebble = Math.pow(edge, 0.55);
        heights[y * W + x] = pebble;

        var idx = (y * W + x) * 4;
        var rough = 0.25 + (1.0 - pebble) * 0.17; // [0.25, 0.42] per MATERIALS.md §3.3
        ormData[idx] = Math.round((0.82 + 0.18 * pebble) * 255);
        ormData[idx + 1] = Math.round(clamp01(rough) * 255);
        ormData[idx + 2] = 0;
        ormData[idx + 3] = 255;
      }
    }

    var normalData = sobelNormalRgbaFromHeight(heights, W, H, 1.85);
    var normalTex = makeRawRgbaTexture(BABYLON, scene, 'afNoseCrackleNormal', normalData, W, H, false);
    var ormTex = makeRawRgbaTexture(BABYLON, scene, 'afNoseCrackleORM', ormData, W, H, false);
    normalTex.uScale = 2.5; normalTex.vScale = 2.5;
    normalTex.level = 0.60;
    ormTex.uScale = 2.5; ormTex.vScale = 2.5;

    cache.noseLeather = { normal: normalTex, orm: ormTex };
    return cache.noseLeather;
  }

  // Fine pore stipple normal for bare skin_smooth (strength 0.15)
  function getSkinSmoothNormalTexture(BABYLON, scene) {
    var cache = getTextureCache(scene);
    if (cache.skinSmoothNormal) return cache.skinSmoothNormal;

    var W = 96, H = 96;
    var heights = new Float32Array(W * H);
    for (var y = 0; y < H; y++) {
      for (var x = 0; x < W; x++) {
        var u = x / W, v = y / H;
        var pores = valueNoiseTileable(u * 36.0, v * 36.0, 36, 36, 509);
        var micro = valueNoiseTileable(u * 18.0, v * 18.0, 18, 18, 613);
        heights[y * W + x] = pores * 0.65 + micro * 0.35;
      }
    }
    var normalData = sobelNormalRgbaFromHeight(heights, W, H, 0.9);
    var tex = makeRawRgbaTexture(BABYLON, scene, 'afSkinSmoothNormal', normalData, W, H, false);
    tex.uScale = 6.0; tex.vScale = 6.0;
    tex.level = 0.15;
    cache.skinSmoothNormal = tex;
    return tex;
  }

  // Longitudinal keratin growth streaks for claw_keratin (strength 0.25)
  function getClawKeratinNormalTexture(BABYLON, scene) {
    var cache = getTextureCache(scene);
    if (cache.clawNormal) return cache.clawNormal;

    var W = 64, H = 64;
    var heights = new Float32Array(W * H);
    for (var y = 0; y < H; y++) {
      for (var x = 0; x < W; x++) {
        var u = x / W, v = y / H;
        heights[y * W + x] = valueNoiseTileable(u * 32.0, v * 4.0, 32, 4, 733);
      }
    }
    var normalData = sobelNormalRgbaFromHeight(heights, W, H, 1.15);
    var tex = makeRawRgbaTexture(BABYLON, scene, 'afClawKeratinNormal', normalData, W, H, false);
    tex.level = 0.25;
    cache.clawNormal = tex;
    return tex;
  }

  // FUR_SHADING.md §6.1: Cutout strand atlas/noise for skinned PBRMaterial shells
  // Alpha encodes strand tip height in [0.46, 1.00]; per-shell COLOR_0.a scales it against alphaCutOff = 0.45.
  function getFurShellCutoutTextures(BABYLON, scene) {
    var cache = getTextureCache(scene);
    if (cache.furShellCutout) return cache.furShellCutout;

    var W = 128, H = 128;
    var rgba = new Uint8Array(W * H * 4);
    var heights = new Float32Array(W * H);

    for (var y = 0; y < H; y++) {
      for (var x = 0; x < W; x++) {
        var u = x / W, v = y / H;
        var clump = valueNoiseTileable(u * 24.0, v * 8.0, 24, 8, 911);
        var strand = valueNoiseTileable(u * 64.0, v * 16.0, 64, 16, 977);
        var micro = hash2D(x, y, 1031);
        var combined = clump * 0.46 + strand * 0.40 + micro * 0.14;
        heights[y * W + x] = strand * 0.7 + clump * 0.3;

        var idx = (y * W + x) * 4;
        var lum = Math.round((0.88 + 0.12 * strand) * 255);
        rgba[idx] = lum;
        rgba[idx + 1] = lum;
        rgba[idx + 2] = lum;
        // Sparse gaps (< 0.18 -> alpha 0) so inner undercoat shows through, plus tapered tip heights [0.47..1.00]
        var tipHeight = combined < 0.17 ? 0.0 : (0.47 + ((combined - 0.17) / 0.83) * 0.53);
        rgba[idx + 3] = Math.round(clamp01(tipHeight) * 255);
      }
    }

    var normalData = sobelNormalRgbaFromHeight(heights, W, H, 1.75);
    var albedoTex = makeRawRgbaTexture(BABYLON, scene, 'afFurShellCutoutAlbedo', rgba, W, H, true);
    albedoTex.hasAlpha = true;
    albedoTex.uScale = 5.0;
    albedoTex.vScale = 3.0;

    var normalTex = makeRawRgbaTexture(BABYLON, scene, 'afFurShellCutoutNormal', normalData, W, H, false);
    normalTex.uScale = 5.0;
    normalTex.vScale = 3.0;
    normalTex.level = 0.85;

    cache.furShellCutout = { albedo: albedoTex, normal: normalTex };
    return cache.furShellCutout;
  }

  // Equirectangular radial-fibre iris + collarette + limbal ring + sclera (ported from materials-lab/scripts/gen_iris.py)
  // Pole v = 0 sits at anterior cornea center (+Z after -PI/2 X rotation on Babylon sphere), v = 1 at posterior pole.
  function getIrisTexture(BABYLON, scene, irisHex, pupilStyle) {
    var normHex = formatSrgbHex(parseSrgbHex(irisHex).r, parseSrgbHex(irisHex).g, parseSrgbHex(irisHex).b);
    var style = pupilStyle || 'round';
    var key = 'iris_' + normHex + '_' + style;
    var cache = getTextureCache(scene);
    if (cache[key]) return cache[key];

    var W = 256, H = 128;
    var data = new Uint8Array(W * H * 4);
    var baseRgb = parseSrgbHex(normHex);
    var hsl = rgbToHsl(baseRgb.r, baseRgb.g, baseRgb.b);
    var outerIris = hslToRgb(hsl.h, clamp01(hsl.s * 1.05), clamp01(hsl.l * 0.58));
    var midIris = baseRgb;
    var innerGold = hslToRgb((hsl.h + 0.02) % 1.0, clamp01(hsl.s * 1.12), clamp01(hsl.l * 1.24 + 0.06));
    var limbalCol = { r: outerIris.r * 0.24, g: outerIris.g * 0.22, b: outerIris.b * 0.20 };
    var scleraCol = { r: 0.867, g: 0.839, b: 0.769 }; // #ddd6c4

    // ~85% mammalian iris coverage per MATERIALS.md §3.6 so eyes show rich amber/species iris with subtle outer sclera crescent
    var PUPIL_TH = 0.34;
    var IRIS_TH = 1.16;
    var LIMBAL_W = 0.090;

    function smoothstep(e0, e1, x) {
      var t = clamp01((x - e0) / ((e1 - e0) || 1e-6));
      return t * t * (3.0 - 2.0 * t);
    }

    var p = 0;
    for (var y = 0; y < H; y++) {
      // Babylon CreateSphere maps v=0 to top pole (+Y) and v=1 to bottom pole (-Y); after +PI/2 X rotation,
      // v=0 faces straight forward (+Z anterior pole) and RawTexture(invertY=false) maps row y=0 to v=0!
      var v = (y + 0.5) / H;
      var theta = v * Math.PI;
      var sinT = Math.sin(theta);
      for (var x = 0; x < W; x++) {
        var phi = ((x + 0.5) / W) * Math.PI * 2.0;
        var nx = sinT * Math.cos(phi);
        var ny = sinT * Math.sin(phi);

        var rNorm = clamp01((theta - PUPIL_TH) / (IRIS_TH - PUPIL_TH));

        // Multi-frequency radial stroma fibres
        var f1 = Math.sin(phi * 58.0 + Math.sin(phi * 7.0) * 1.6) * 0.5 + 0.5;
        var f2 = Math.sin(phi * 119.0 - Math.cos(phi * 13.0) * 1.3 + rNorm * 3.2) * 0.5 + 0.5;
        var f3 = Math.sin(phi * 29.0 + 1.1) * 0.5 + 0.5;
        var fibre = clamp01(f1 * 0.46 + f2 * 0.34 + f3 * 0.20);

        // Collarette starburst ring around rNorm ~ 0.30
        var colDist = rNorm - (0.30 + 0.045 * Math.sin(phi * 19.0 + f3 * 2.2));
        var collarette = Math.exp(-(colDist * colDist) / (2.0 * 0.065 * 0.065));

        var baseMix = smoothstep(0.0, 0.92, rNorm);
        var ir = innerGold.r * (1.0 - baseMix) + outerIris.r * baseMix;
        var ig = innerGold.g * (1.0 - baseMix) + outerIris.g * baseMix;
        var ib = innerGold.b * (1.0 - baseMix) + outerIris.b * baseMix;
        ir = ir * (0.76 + 0.44 * fibre) + midIris.r * collarette * 0.32;
        ig = ig * (0.76 + 0.44 * fibre) + midIris.g * collarette * 0.30;
        ib = ib * (0.76 + 0.44 * fibre) + midIris.b * collarette * 0.22;

        // Dark limbal ring at outer iris boundary
        var limbal = smoothstep(IRIS_TH - LIMBAL_W, IRIS_TH - 0.01, theta) * (1.0 - smoothstep(IRIS_TH, IRIS_TH + 0.035, theta));
        ir = ir * (1.0 - limbal * 0.82) + limbalCol.r * (limbal * 0.82);
        ig = ig * (1.0 - limbal * 0.82) + limbalCol.g * (limbal * 0.82);
        ib = ib * (1.0 - limbal * 0.82) + limbalCol.b * (limbal * 0.82);

        // Sclera outside iris with subtle warm episcleral tint posteriorly
        var scleraMask = smoothstep(IRIS_TH - 0.012, IRIS_TH + 0.035, theta);
        var vein = smoothstep(IRIS_TH + 0.12, Math.PI * 0.72, theta) * (0.05 + 0.03 * f3);
        var sr = scleraCol.r + vein * 0.06;
        var sg = scleraCol.g - vein * 0.05;
        var sb = scleraCol.b - vein * 0.06;

        var cr = ir * (1.0 - scleraMask) + sr * scleraMask;
        var cg = ig * (1.0 - scleraMask) + sg * scleraMask;
        var cb = ib * (1.0 - scleraMask) + sb * scleraMask;

        // Pupil aperture (round or vertical feline/draconic slit)
        var pupilMask = 0.0;
        if (style === 'slit') {
          // Vertical slit along ny with narrow nx width
          var slitMetric = Math.sqrt((nx / 0.075) * (nx / 0.075) + (ny / 0.34) * (ny / 0.34));
          if (theta < IRIS_TH * 0.85) {
            pupilMask = 1.0 - smoothstep(0.84, 1.04, slitMetric);
          }
        } else {
          pupilMask = 1.0 - smoothstep(PUPIL_TH - 0.025, PUPIL_TH + 0.018, theta);
        }

        var pupCol = 0.022;
        cr = cr * (1.0 - pupilMask) + pupCol * pupilMask;
        cg = cg * (1.0 - pupilMask) + pupCol * pupilMask;
        cb = cb * (1.0 - pupilMask) + (pupCol * 1.08) * pupilMask;

        data[p++] = Math.round(clamp01(cr) * 255);
        data[p++] = Math.round(clamp01(cg) * 255);
        data[p++] = Math.round(clamp01(cb) * 255);
        data[p++] = 255;
      }
    }

    var tex = makeRawRgbaTexture(BABYLON, scene, 'afIris_' + normHex.slice(1) + '_' + style, data, W, H, true);
    cache[key] = tex;
    return tex;
  }

  // =========================================================================
  // 4. Studio Lighting, ACES Tone Mapping, Shadows & Cyber-Only Bloom
  // =========================================================================

  function configureStudioLightingAndPost(BABYLON, scene, options) {
    var opts = options || {};
    var envTex = createProceduralStudioEnvironment(BABYLON, scene);

    // ACES Filmic Tone Mapping
    if (scene.imageProcessingConfiguration) {
      scene.imageProcessingConfiguration.toneMappingEnabled = true;
      scene.imageProcessingConfiguration.toneMappingType = BABYLON.ImageProcessingConfiguration.TONEMAPPING_ACES;
      scene.imageProcessingConfiguration.exposure = typeof opts.exposure === 'number' ? opts.exposure : 1.08;
      scene.imageProcessingConfiguration.contrast = typeof opts.contrast === 'number' ? opts.contrast : 1.06;
    }

    // Balanced studio 3-point + sky-fill rig complementing the spherical-harmonics IBL cubemap.
    // Uses DirectionalLight instead of HemisphericLight so NdotL <= 0 clamps cleanly to 0.0 and avoids
    // Babylon 7.x's anisotropic Smith G2 0.5/0 singularity on grazing downward normals.
    var hemiLight = new BABYLON.DirectionalLight('hemiLight', new BABYLON.Vector3(0.08, -1.0, -0.18).normalize(), scene);
    hemiLight.intensity = 0.34;
    hemiLight.diffuse = new BABYLON.Color3(0.92, 0.94, 1.0);
    hemiLight.specular = new BABYLON.Color3(0.0, 0.0, 0.0);

    var keyLight = new BABYLON.DirectionalLight('keyLight', new BABYLON.Vector3(-0.52, -0.78, -0.44).normalize(), scene);
    keyLight.position = new BABYLON.Vector3(2.6, 3.8, 2.4);
    keyLight.intensity = 1.65;
    keyLight.diffuse = new BABYLON.Color3(1.0, 0.96, 0.91);
    keyLight.specular = new BABYLON.Color3(1.0, 0.98, 0.95);
    keyLight.shadowMinZ = 0.4;
    keyLight.shadowMaxZ = 9.5;

    var rimLight = new BABYLON.DirectionalLight('rimLight', new BABYLON.Vector3(0.55, -0.25, 0.80).normalize(), scene);
    rimLight.intensity = 0.62;
    rimLight.diffuse = new BABYLON.Color3(0.68, 0.78, 0.98);

    var fillLight = new BABYLON.PointLight('fillLight', new BABYLON.Vector3(-1.8, 1.35, 1.9), scene);
    fillLight.intensity = 0.32;
    fillLight.diffuse = new BABYLON.Color3(0.84, 0.88, 0.98);

    // Key light directional shadows (graceful fallback on NullEngine / restricted contexts)
    var shadowGenerator = null;
    try {
      shadowGenerator = new BABYLON.ShadowGenerator(opts.shadowMapSize || 1024, keyLight);
      shadowGenerator.usePercentageCloserFiltering = true;
      shadowGenerator.filteringQuality = BABYLON.ShadowGenerator.QUALITY_MEDIUM;
      shadowGenerator.bias = 0.0025;
      shadowGenerator.normalBias = 0.022;
      shadowGenerator.darkness = 0.28;
    } catch (_err) {
      shadowGenerator = null;
    }

    // Selective GlowLayer: strictly limited to cyber/emissive parts (never eyes, teeth, skin, or fur)
    var glowLayer = null;
    try {
      glowLayer = new BABYLON.GlowLayer('cyberGlowLayer', scene, {
        mainTextureSamples: 2,
        blurKernelSize: 24
      });
      glowLayer.intensity = 0.52;
      glowLayer.customEmissiveColorSelector = function (mesh, _subMesh, material, result) {
        var meshAllowed = !!(mesh && mesh.metadata && mesh.metadata.allowCyberBloom === true);
        var matAllowed = !!(material && material.metadata && material.metadata.allowCyberBloom === true);
        if ((meshAllowed || matAllowed) && material && material.emissiveColor) {
          var ec = material.emissiveColor;
          result.set(ec.r, ec.g, ec.b, 1.0);
        } else {
          result.set(0.0, 0.0, 0.0, 0.0);
        }
      };
    } catch (_err2) {
      glowLayer = null;
    }

    var rig = {
      environmentTexture: envTex,
      hemiLight: hemiLight,
      keyLight: keyLight,
      rimLight: rimLight,
      fillLight: fillLight,
      shadowGenerator: shadowGenerator,
      glowLayer: glowLayer,
      registerShadowCaster: function (mesh, receiveShadows) {
        if (!mesh) return;
        // Modular overlapping body lofts cast crisp shadows onto the stage pedestal without internal socket cap self-shadow bands
        mesh.receiveShadows = receiveShadows === true;
        if (shadowGenerator && typeof shadowGenerator.addShadowCaster === 'function') {
          shadowGenerator.addShadowCaster(mesh, false);
        }
      }
    };
    scene.__afStudioLightingRig = rig;
    return rig;
  }

  // =========================================================================
  // 5. Calibrated 8-Slot + FurCard PBRMaterial Builder & Live Palette Sync
  // =========================================================================

  function initOrganicPbrDefaults(BABYLON, mat, recordId, srgbDefault) {
    mat.metallic = 0.0;
    mat.backFaceCulling = true;
    mat.twoSidedLighting = false;
    mat.usePhysicalLightFalloff = false;
    mat.emissiveColor = new BABYLON.Color3(0, 0, 0);
    if (mat.clearCoat) {
      mat.clearCoat.remapF0OnInterfaceChange = false;
    }
    if (mat.anisotropy) {
      mat.anisotropy.legacy = false;
    }
    mat.metadata = {
      canonicalId: recordId,
      isOrganic: true,
      srgbDefault: srgbDefault || '#ffffff',
      allowCyberBloom: false
    };
    return mat;
  }

  function createAvatarMaterials(BABYLON, scene, options) {
    var opts = options || {};
    var cols = opts.colors || {};
    var optPrimaryHex = opts.primaryHex || cols.primary;
    var optSecondaryHex = opts.secondaryHex || cols.secondary;
    var optAccentHex = opts.accentHex || cols.accent;
    var optGlowHex = opts.glowHex || cols.glow;
    var optClawHex = opts.clawHex || cols.claws;
    var optIrisHex = opts.irisHex || cols.iris || cols.glow;
    createProceduralStudioEnvironment(BABYLON, scene);

    var peltTex = getShortFurPeltTextures(BABYLON, scene);
    var noseTex = getNoseLeatherTextures(BABYLON, scene);
    var skinNormal = getSkinSmoothNormalTexture(BABYLON, scene);
    var clawNormal = getClawKeratinNormalTexture(BABYLON, scene);
    var shellTex = getFurShellCutoutTextures(BABYLON, scene);

    // 1. skin_smooth (bare skin / sleek finish / inner ear / muzzle pads)
    var skinSmooth = initOrganicPbrDefaults(BABYLON, new BABYLON.PBRMaterial('mat_skin_smooth', scene), 'skin_smooth', '#a9745a');
    skinSmooth.albedoColor = new BABYLON.Color3(1, 1, 1); // Tinted by linearized COLOR_0 on lofts
    skinSmooth.roughness = 0.55;
    skinSmooth.indexOfRefraction = 1.40;
    skinSmooth.bumpTexture = skinNormal;

    // 2. skin_furred_base (furred body lofts with directional pelt maps + Charlie sheen + anisotropy)
    var skinFurredBase = initOrganicPbrDefaults(BABYLON, new BABYLON.PBRMaterial('mat_skin_furred_base', scene), 'skin_furred_base', '#6b4c33');
    skinFurredBase.albedoColor = new BABYLON.Color3(1, 1, 1); // Tinted by linearized COLOR_0 on lofts
    skinFurredBase.albedoTexture = peltTex.albedo;
    skinFurredBase.bumpTexture = peltTex.normal;
    skinFurredBase.metallicTexture = peltTex.orm;
    skinFurredBase.useRoughnessFromMetallicTextureAlpha = false;
    skinFurredBase.useRoughnessFromMetallicTextureGreen = true;
    skinFurredBase.useMetallnessFromMetallicTextureBlue = true;
    skinFurredBase.roughness = 0.88;
    skinFurredBase.indexOfRefraction = 1.45;
    skinFurredBase.sheen.isEnabled = true;
    skinFurredBase.sheen.intensity = 1.0;
    skinFurredBase.sheen.color = new BABYLON.Color3(0.18, 0.14, 0.10);
    skinFurredBase.sheen.roughness = 0.55;
    skinFurredBase.anisotropy.isEnabled = true;
    skinFurredBase.anisotropy.intensity = 0.30;
    skinFurredBase.anisotropy.angle = Math.PI * 0.5;
    skinFurredBase.anisotropy.texture = peltTex.flow;

    // Dedicated short-fur coat material for ruff/tail base pass (1 fur draw call on mobile, base pass on desktop)
    var furCoat = initOrganicPbrDefaults(BABYLON, new BABYLON.PBRMaterial('mat_fur_coat_pelt', scene), 'skin_furred_base', '#6b4c33');
    furCoat.albedoColor = new BABYLON.Color3(1, 1, 1);
    furCoat.albedoTexture = peltTex.albedo;
    furCoat.bumpTexture = peltTex.normal;
    furCoat.metallicTexture = peltTex.orm;
    furCoat.useRoughnessFromMetallicTextureAlpha = false;
    furCoat.useRoughnessFromMetallicTextureGreen = true;
    furCoat.useMetallnessFromMetallicTextureBlue = true;
    furCoat.roughness = 0.58;
    furCoat.indexOfRefraction = 1.45;
    furCoat.sheen.isEnabled = true;
    furCoat.sheen.intensity = 1.0;
    furCoat.sheen.color = new BABYLON.Color3(0.18, 0.14, 0.10);
    furCoat.sheen.roughness = 0.55;
    furCoat.anisotropy.isEnabled = true;
    furCoat.anisotropy.intensity = 0.42;
    furCoat.anisotropy.angle = Math.PI * 0.5;
    furCoat.anisotropy.texture = peltTex.flow;
    furCoat.metadata.isFurMaterial = true;

    // 3. nose_leather (#3a2a26 wet rhinarium with polygonal crackle normal + clearcoat 0.25)
    var noseLeather = initOrganicPbrDefaults(BABYLON, new BABYLON.PBRMaterial('mat_nose_leather', scene), 'nose_leather', '#3a2a26');
    noseLeather.albedoColor = srgbHexToLinearColor3(BABYLON, '#3a2a26');
    noseLeather.roughness = 0.32;
    noseLeather.indexOfRefraction = 1.42;
    noseLeather.bumpTexture = noseTex.normal;
    noseLeather.metallicTexture = noseTex.orm;
    noseLeather.useRoughnessFromMetallicTextureAlpha = false;
    noseLeather.useRoughnessFromMetallicTextureGreen = true;
    noseLeather.useMetallnessFromMetallicTextureBlue = true;
    noseLeather.clearCoat.isEnabled = true;
    noseLeather.clearCoat.intensity = 0.25;
    noseLeather.clearCoat.roughness = 0.25;

    // 4. teeth_enamel (#e9e1cd ivory enamel crown + saliva film clearcoat 0.15 + IOR 1.63)
    var teethEnamel = initOrganicPbrDefaults(BABYLON, new BABYLON.PBRMaterial('mat_teeth_enamel', scene), 'teeth_enamel', '#e9e1cd');
    teethEnamel.albedoColor = srgbHexToLinearColor3(BABYLON, '#e9e1cd');
    teethEnamel.roughness = 0.22;
    teethEnamel.indexOfRefraction = 1.63;
    teethEnamel.clearCoat.isEnabled = true;
    teethEnamel.clearCoat.intensity = 0.15;
    teethEnamel.clearCoat.roughness = 0.15;

    // 5. claw_keratin (keratin claws/horns with longitudinal streak normal + anisotropy 0.45 + IOR 1.55)
    var clawKeratin = initOrganicPbrDefaults(BABYLON, new BABYLON.PBRMaterial('mat_claw_keratin', scene), 'claw_keratin', '#4a3f33');
    clawKeratin.albedoColor = srgbHexToLinearColor3(BABYLON, optClawHex || '#4a3f33');
    clawKeratin.roughness = 0.45;
    clawKeratin.indexOfRefraction = 1.55;
    clawKeratin.bumpTexture = clawNormal;
    clawKeratin.anisotropy.isEnabled = true;
    clawKeratin.anisotropy.intensity = 0.45;
    clawKeratin.anisotropy.angle = Math.PI * 0.5;

    // 6a. eye.iris_sclera_ball (textured radial-fibre iris + sclera, zero emissive)
    var eyeIris = initOrganicPbrDefaults(BABYLON, new BABYLON.PBRMaterial('mat_eye_iris_sclera', scene), 'eye.iris_sclera_ball', '#d9a441');
    eyeIris.albedoColor = new BABYLON.Color3(1, 1, 1);
    eyeIris.albedoTexture = getIrisTexture(BABYLON, scene, optIrisHex || '#d9a441', opts.pupilStyle || 'round');
    eyeIris.roughness = 0.12;
    eyeIris.indexOfRefraction = 1.40;
    eyeIris.clearCoat.isEnabled = true;
    eyeIris.clearCoat.intensity = 0.60;
    eyeIris.clearCoat.roughness = 0.08;

    // 6b. eye.cornea_shell (1.376 IOR refractive tear-film shell, transmission 1.0, roughness 0.04)
    var eyeCornea = initOrganicPbrDefaults(BABYLON, new BABYLON.PBRMaterial('mat_eye_cornea_shell', scene), 'eye.cornea_shell', '#ffffff');
    eyeCornea.albedoColor = new BABYLON.Color3(1, 1, 1);
    eyeCornea.roughness = 0.04;
    eyeCornea.indexOfRefraction = 1.376;
    eyeCornea.subSurface.isRefractionEnabled = true;
    eyeCornea.subSurface.refractionIntensity = 1.0;
    eyeCornea.subSurface.indexOfRefraction = 1.376;
    eyeCornea.subSurface.minimumThickness = 0.0005;
    eyeCornea.subSurface.maximumThickness = 0.0006;
    // Slight alpha + specular Fresnel environment reflection so iris fibers read crisply in WebGL1/2 AND export KHR_materials_transmission + KHR_materials_ior
    eyeCornea.alpha = 0.16;
    eyeCornea.transparencyMode = BABYLON.PBRMaterial.PBRMATERIAL_ALPHABLEND;
    eyeCornea.forceAlphaTest = false;
    eyeCornea.separateCullingPass = true;

    // 7. tongue_mouth (#b85c68 vascular oral mucosa + permanent saliva clearcoat 0.45)
    var tongueMouth = initOrganicPbrDefaults(BABYLON, new BABYLON.PBRMaterial('mat_tongue_mouth', scene), 'tongue_mouth', '#b85c68');
    tongueMouth.albedoColor = srgbHexToLinearColor3(BABYLON, '#b85c68');
    tongueMouth.roughness = 0.20;
    tongueMouth.indexOfRefraction = 1.38;
    tongueMouth.clearCoat.isEnabled = true;
    tongueMouth.clearCoat.intensity = 0.45;
    tongueMouth.clearCoat.roughness = 0.12;

    // 8. scar_tissue (derived from host skin: L +15%, S -35%, roughness 0.38, sheen 0.15)
    var scarHex = deriveScarHex(optPrimaryHex || '#a9745a');
    var scarTissue = initOrganicPbrDefaults(BABYLON, new BABYLON.PBRMaterial('mat_scar_tissue', scene), 'scar_tissue', scarHex);
    scarTissue.albedoColor = srgbHexToLinearColor3(BABYLON, scarHex);
    scarTissue.roughness = 0.38;
    scarTissue.indexOfRefraction = 1.42;
    scarTissue.sheen.isEnabled = true;
    scarTissue.sheen.intensity = 1.0;
    scarTissue.sheen.color = new BABYLON.Color3(0.08, 0.065, 0.055);
    scarTissue.sheen.roughness = 0.60;

    // 9. fur_card (FUR_SHADING.md §6.1: alphaMode MASK cutoff 0.45 + anisotropy 0.72 + Charlie sheen)
    var furCard = initOrganicPbrDefaults(BABYLON, new BABYLON.PBRMaterial('mat_fur_card', scene), 'fur_card', '#7a5838');
    furCard.albedoColor = new BABYLON.Color3(1, 1, 1);
    furCard.albedoTexture = shellTex.albedo;
    furCard.useAlphaFromAlbedoTexture = true;
    furCard.transparencyMode = BABYLON.PBRMaterial.PBRMATERIAL_ALPHATEST;
    furCard.alphaCutOff = 0.45;
    furCard.bumpTexture = shellTex.normal;
    furCard.roughness = 0.46;
    furCard.indexOfRefraction = 1.55;
    furCard.sheen.isEnabled = true;
    furCard.sheen.intensity = 1.0;
    furCard.sheen.color = new BABYLON.Color3(0.18, 0.14, 0.10);
    furCard.sheen.roughness = 0.55;
    furCard.anisotropy.isEnabled = true;
    furCard.anisotropy.intensity = 0.72;
    furCard.anisotropy.angle = Math.PI * 0.5;
    furCard.metadata.isFurMaterial = true;
    furCard.metadata.isFurShellMaterial = true;

    // Non-organic Studio helper materials (PBR cyber/visor/glow/membrane + unlit UI helpers)
    var primary = initOrganicPbrDefaults(BABYLON, new BABYLON.PBRMaterial('mat_palette_primary', scene), 'skin_smooth', optPrimaryHex || '#6366f1');
    primary.albedoColor = srgbHexToLinearColor3(BABYLON, optPrimaryHex || '#6366f1');
    primary.roughness = 0.52;

    var secondary = initOrganicPbrDefaults(BABYLON, new BABYLON.PBRMaterial('mat_palette_secondary', scene), 'skin_smooth', optSecondaryHex || '#ec4899');
    secondary.albedoColor = srgbHexToLinearColor3(BABYLON, optSecondaryHex || '#ec4899');
    secondary.roughness = 0.50;

    var accent = initOrganicPbrDefaults(BABYLON, new BABYLON.PBRMaterial('mat_palette_accent', scene), 'skin_smooth', optAccentHex || '#f59e0b');
    accent.albedoColor = srgbHexToLinearColor3(BABYLON, optAccentHex || '#f59e0b');
    accent.roughness = 0.48;

    var glow = new BABYLON.PBRMaterial('mat_cyber_glow', scene);
    glow.metallic = 0.15;
    glow.roughness = 0.22;
    glow.albedoColor = srgbHexToLinearColor3(BABYLON, optGlowHex || '#38bdf8');
    glow.emissiveColor = srgbHexToLinearColor3(BABYLON, optGlowHex || '#38bdf8').scale(0.95);
    glow.metadata = { canonicalId: 'cyber_emissive', isOrganic: false, allowCyberBloom: true };

    var visor = new BABYLON.PBRMaterial('mat_cyber_visor', scene);
    visor.albedoColor = new BABYLON.Color3(0.015, 0.02, 0.035);
    visor.metallic = 0.82;
    visor.roughness = 0.08;
    visor.alpha = 0.90;
    visor.transparencyMode = BABYLON.PBRMaterial.PBRMATERIAL_ALPHABLEND;
    visor.clearCoat.isEnabled = true;
    visor.clearCoat.intensity = 0.90;
    visor.clearCoat.roughness = 0.04;
    visor.clearCoat.remapF0OnInterfaceChange = false;
    visor.metadata = { canonicalId: 'cyber_visor', isOrganic: false, allowCyberBloom: false };

    var cyber = new BABYLON.PBRMaterial('mat_cyber_chassis', scene);
    cyber.albedoColor = new BABYLON.Color3(0.05, 0.06, 0.085);
    cyber.metallic = 0.78;
    cyber.roughness = 0.26;
    cyber.metadata = { canonicalId: 'cyber_chassis', isOrganic: false, allowCyberBloom: false };

    var wingMembrane = initOrganicPbrDefaults(BABYLON, new BABYLON.PBRMaterial('mat_wing_membrane', scene), 'skin_smooth', optSecondaryHex || '#ec4899');
    wingMembrane.albedoColor = srgbHexToLinearColor3(BABYLON, optSecondaryHex || '#ec4899');
    wingMembrane.roughness = 0.42;
    wingMembrane.backFaceCulling = false;
    wingMembrane.twoSidedLighting = true;

    var weightHeatmap = new BABYLON.PBRMaterial('mat_weight_heatmap', scene);
    weightHeatmap.albedoColor = new BABYLON.Color3(1, 1, 1);
    weightHeatmap.metallic = 0.0;
    weightHeatmap.roughness = 0.65;
    weightHeatmap.unlit = true;
    weightHeatmap.metadata = { canonicalId: 'debug_heatmap', isOrganic: false, allowCyberBloom: false };

    // Non-avatar viewport gizmo materials (joint markers, pedestal, socket drop rings)
    var boneJoint = new BABYLON.PBRMaterial('mat_gizmo_joint', scene);
    boneJoint.albedoColor = new BABYLON.Color3(0.22, 0.74, 0.97);
    boneJoint.emissiveColor = new BABYLON.Color3(0.14, 0.50, 0.72);
    boneJoint.unlit = true;
    boneJoint.alpha = 0.88;
    boneJoint.transparencyMode = BABYLON.PBRMaterial.PBRMATERIAL_ALPHABLEND;
    boneJoint.disableDepthWrite = true;
    boneJoint.metadata = { isGizmo: true, isOrganic: false, allowCyberBloom: false };

    var boneSelected = new BABYLON.PBRMaterial('mat_gizmo_joint_selected', scene);
    boneSelected.albedoColor = new BABYLON.Color3(0.98, 0.75, 0.14);
    boneSelected.emissiveColor = new BABYLON.Color3(0.95, 0.60, 0.06);
    boneSelected.unlit = true;
    boneSelected.disableDepthWrite = true;
    boneSelected.metadata = { isGizmo: true, isOrganic: false, allowCyberBloom: false };

    var socketRing = new BABYLON.PBRMaterial('mat_gizmo_socket', scene);
    socketRing.albedoColor = new BABYLON.Color3(0.66, 0.33, 0.97);
    socketRing.emissiveColor = new BABYLON.Color3(0.55, 0.25, 0.88);
    socketRing.unlit = true;
    socketRing.alpha = 0.0;
    socketRing.transparencyMode = BABYLON.PBRMaterial.PBRMATERIAL_ALPHABLEND;
    socketRing.metadata = { isGizmo: true, isOrganic: false, allowCyberBloom: false };

    var pedestal = new BABYLON.PBRMaterial('mat_gizmo_pedestal', scene);
    pedestal.albedoColor = new BABYLON.Color3(0.025, 0.030, 0.048);
    pedestal.metallic = 0.25;
    pedestal.roughness = 0.55;
    pedestal.alpha = 0.92;
    pedestal.transparencyMode = BABYLON.PBRMaterial.PBRMATERIAL_ALPHABLEND;
    pedestal.metadata = { isGizmo: true, isOrganic: false, allowCyberBloom: false };

    var canonicalSlots = {
      skin_smooth: skinSmooth,
      skin_furred_base: skinFurredBase,
      nose_leather: noseLeather,
      teeth_enamel: teethEnamel,
      claw_keratin: clawKeratin,
      eye: {
        iris_sclera_ball: eyeIris,
        cornea_shell: eyeCornea
      },
      tongue_mouth: tongueMouth,
      scar_tissue: scarTissue,
      fur_card: furCard
    };

    return {
      // Active organic surface alias switched cleanly in syncAvatarMaterials (fur -> skinFurredBase, sleek/scales -> skinSmooth)
      organicSkin: skinFurredBase,
      skinSmooth: skinSmooth,
      skinFurredBase: skinFurredBase,
      furCoat: furCoat,
      furCard: furCard,
      noseLeather: noseLeather,
      teethEnamel: teethEnamel,
      claws: clawKeratin,
      clawKeratin: clawKeratin,
      eyeIris: eyeIris,
      eyeCornea: eyeCornea,
      tongueMouth: tongueMouth,
      scarTissue: scarTissue,
      primary: primary,
      secondary: secondary,
      accent: accent,
      glow: glow,
      visor: visor,
      cyber: cyber,
      wingMembrane: wingMembrane,
      weightHeatmap: weightHeatmap,
      boneJoint: boneJoint,
      boneSelected: boneSelected,
      socketRing: socketRing,
      pedestal: pedestal,
      canonicalSlots: canonicalSlots
    };
  }

  function resolvePupilStyle(state) {
    if (!state || !state.equipped) return 'round';
    var headId = String(state.equipped.head || '');
    if (headId === 'head_feline' || headId === 'head_leopard' || headId === 'head_dragon') return 'slit';
    return 'round';
  }

  function syncAvatarMaterials(BABYLON, scene, materials, state) {
    if (!materials || !state || !state.colors) return;

    var colors = state.colors;
    var finish = colors.finish || 'fur';
    var peltTex = getShortFurPeltTextures(BABYLON, scene);
    var skinNormal = getSkinSmoothNormalTexture(BABYLON, scene);

    var linPrimary = srgbHexToLinearColor3(BABYLON, colors.primary || '#6b4c33');
    var linSecondary = srgbHexToLinearColor3(BABYLON, colors.secondary || '#a3805c');
    var linAccent = srgbHexToLinearColor3(BABYLON, colors.accent || '#d9a441');
    var linGlow = srgbHexToLinearColor3(BABYLON, colors.glow || '#38bdf8');
    var linClaws = srgbHexToLinearColor3(BABYLON, colors.claws || '#4a3f33');

    materials.primary.albedoColor = linPrimary;
    materials.secondary.albedoColor = linSecondary;
    materials.accent.albedoColor = linAccent;

    // Claws stay strictly dielectric keratin (metallic = 0.0)
    materials.claws.metallic = 0.0;
    materials.claws.albedoColor = linClaws;

    // Nose leather (#3a2a26 calibrated default) & Teeth enamel (#e9e1cd calibrated default)
    materials.noseLeather.metallic = 0.0;
    materials.noseLeather.albedoColor = srgbHexToLinearColor3(BABYLON, '#3a2a26');
    materials.teethEnamel.metallic = 0.0;
    materials.teethEnamel.albedoColor = srgbHexToLinearColor3(BABYLON, '#e9e1cd');
    materials.tongueMouth.metallic = 0.0;
    materials.tongueMouth.albedoColor = srgbHexToLinearColor3(BABYLON, '#b85c68');

    // Scar tissue derived from host primary skin colour (L +15%, S -35%)
    var scarHex = deriveScarHex(colors.primary || '#a9745a');
    materials.scarTissue.metallic = 0.0;
    materials.scarTissue.albedoColor = srgbHexToLinearColor3(BABYLON, scarHex);
    materials.scarTissue.metadata.srgbDerived = scarHex;

    // Composite eye iris texture driven by Iris picker (colors.iris || colors.glow) + species pupil family
    var irisHex = colors.iris || colors.glow || colors.accent || '#d9a441';
    var pupilStyle = resolvePupilStyle(state);
    materials.eyeIris.metallic = 0.0;
    materials.eyeIris.albedoTexture = getIrisTexture(BABYLON, scene, irisHex, pupilStyle);
    materials.eyeCornea.metallic = 0.0;
    materials.eyeCornea.indexOfRefraction = 1.376;

    // Coat sheen tint derived from secondary/guard-hair highlight colour (never pure white)
    var sheenRgb = deriveSheenLinearRGB(colors.secondary || colors.primary || '#7a5838', 0.60);
    var cardSheenRgb = deriveSheenLinearRGB(colors.secondary || colors.primary || '#7a5838', 0.35);

    materials.skinFurredBase.metallic = 0.0;
    materials.furCoat.metallic = 0.0;
    materials.furCard.metallic = 0.0;
    materials.skinSmooth.metallic = 0.0;

    materials.skinFurredBase.sheen.color.set(sheenRgb.r, sheenRgb.g, sheenRgb.b);
    materials.furCoat.sheen.color.set(sheenRgb.r, sheenRgb.g, sheenRgb.b);
    materials.furCard.sheen.color.set(cardSheenRgb.r, cardSheenRgb.g, cardSheenRgb.b);

    // Finish mode drives organic surface response via roughness / clearcoat / sheen while keeping metallic === 0.0!
    if (finish === 'fur') {
      materials.organicSkin = materials.skinFurredBase;
      materials.skinFurredBase.albedoTexture = peltTex.albedo;
      materials.skinFurredBase.bumpTexture = peltTex.normal;
      materials.skinFurredBase.sheen.isEnabled = true;
      materials.skinFurredBase.anisotropy.isEnabled = true;
      materials.skinFurredBase.clearCoat.isEnabled = false;
    } else if (finish === 'sleek') {
      materials.organicSkin = materials.skinSmooth;
      materials.skinSmooth.roughness = 0.48;
      materials.skinSmooth.bumpTexture = skinNormal;
      materials.skinSmooth.clearCoat.isEnabled = true;
      materials.skinSmooth.clearCoat.intensity = 0.14;
      materials.skinSmooth.clearCoat.roughness = 0.28;
    } else if (finish === 'scales') {
      materials.organicSkin = materials.skinSmooth;
      materials.skinSmooth.roughness = 0.32;
      materials.skinSmooth.bumpTexture = skinNormal;
      materials.skinSmooth.clearCoat.isEnabled = true;
      materials.skinSmooth.clearCoat.intensity = 0.35;
      materials.skinSmooth.clearCoat.roughness = 0.16;
    } else if (finish === 'cyber') {
      // Organic anatomy still keeps metallic === 0.0 per biological guardrail; glossy polymer clearcoat gives synthetic sheen
      materials.organicSkin = materials.skinSmooth;
      materials.skinSmooth.roughness = 0.24;
      materials.skinSmooth.bumpTexture = skinNormal;
      materials.skinSmooth.clearCoat.isEnabled = true;
      materials.skinSmooth.clearCoat.intensity = 0.65;
      materials.skinSmooth.clearCoat.roughness = 0.08;
    }

    // Cyber emissives & wing membranes
    materials.glow.albedoColor = linGlow;
    materials.glow.emissiveColor = linGlow.scale(0.95);

    var isHoloWing = !!(state.equipped && state.equipped.wings === 'wing_holo');
    materials.wingMembrane.metallic = 0.0;
    materials.wingMembrane.albedoColor = linSecondary.scale(0.92);
    materials.wingMembrane.emissiveColor = isHoloWing ? linGlow.scale(0.32) : new BABYLON.Color3(0, 0, 0);
    materials.wingMembrane.metadata.allowCyberBloom = isHoloWing;
    materials.wingMembrane.alpha = isHoloWing ? 0.68 : 1.0;
    materials.wingMembrane.transparencyMode = isHoloWing
      ? BABYLON.PBRMaterial.PBRMATERIAL_ALPHABLEND
      : BABYLON.PBRMaterial.PBRMATERIAL_OPAQUE;

    var wf = !!state.wireframe;
    [
      materials.skinSmooth, materials.skinFurredBase, materials.furCoat, materials.furCard,
      materials.noseLeather, materials.teethEnamel, materials.claws, materials.eyeIris,
      materials.eyeCornea, materials.tongueMouth, materials.scarTissue,
      materials.primary, materials.secondary, materials.accent, materials.wingMembrane,
      materials.weightHeatmap
    ].forEach(function (m) {
      if (m) m.wireframe = wf;
    });
  }

  // =========================================================================
  // 6. Front-Sided Closed Loft Geometry, Outward Winding, Linear COLOR_0 & Tangents
  // =========================================================================

  function computeRingCentroidAndRadius(BABYLON, ring) {
    var cx = 0, cy = 0, cz = 0, n = ring.length || 1;
    for (var i = 0; i < ring.length; i++) {
      cx += ring[i].x; cy += ring[i].y; cz += ring[i].z;
    }
    cx /= n; cy /= n; cz /= n;
    var rSum = 0;
    for (var j = 0; j < ring.length; j++) {
      var dx = ring[j].x - cx, dy = ring[j].y - cy, dz = ring[j].z - cz;
      rSum += Math.sqrt(dx * dx + dy * dy + dz * dz);
    }
    return { center: new BABYLON.Vector3(cx, cy, cz), avgRadius: rSum / n };
  }

  function makeRoundedCapRings(BABYLON, ring, adjacentCenter, shrinkRadius) {
    var info = computeRingCentroidAndRadius(BABYLON, ring);
    var chordAxis = info.center.subtract(adjacentCenter);
    if (chordAxis.lengthSquared() > 1e-10) {
      chordAxis.normalize();
    } else {
      chordAxis.set(0, 1, 0);
    }
    // Use ring plane normal oriented away from adjacentCenter so angled limb caps never fold over themselves
    var axis = chordAxis.clone();
    if (ring.length >= 4) {
      var r0 = ring[0].subtract(info.center);
      var rq = ring[Math.floor(ring.length * 0.25)].subtract(info.center);
      var planeN = BABYLON.Vector3.Cross(r0, rq);
      if (planeN.lengthSquared() > 1e-10) {
        planeN.normalize();
        if (BABYLON.Vector3.Dot(planeN, chordAxis) < 0) planeN.scaleInPlace(-1);
        axis = planeN.scale(0.75).add(chordAxis.scale(0.25)).normalize();
      }
    }
    var domeHeight = Math.min(0.022, info.avgRadius * 0.24);
    var midCenter = info.center.add(axis.scale(domeHeight * 0.62));
    var poleCenter = info.center.add(axis.scale(domeHeight));
    var midRing = [];
    var poleRing = [];
    for (var i = 0; i < ring.length; i++) {
      var radial = ring[i].subtract(info.center);
      var rl = radial.length();
      midRing.push(midCenter.add(radial.scale(0.68)));
      var tiny = radial.clone();
      if (rl > 1e-6) {
        tiny.scaleInPlace(shrinkRadius / rl);
      }
      poleRing.push(poleCenter.add(tiny));
    }
    return { midRing: midRing, poleRing: poleRing };
  }

  function computeTangentAttribute(positions, normals, uvs, indices) {
    var vCount = (positions.length / 3) | 0;
    var tanAccum = new Float32Array(vCount * 3);
    var bitanAccum = new Float32Array(vCount * 3);
    var tangents = new Float32Array(vCount * 4);

    if (indices && uvs && indices.length >= 3) {
      for (var t = 0; t + 2 < indices.length; t += 3) {
        var i0 = indices[t], i1 = indices[t + 1], i2 = indices[t + 2];
        var p0x = positions[i0 * 3], p0y = positions[i0 * 3 + 1], p0z = positions[i0 * 3 + 2];
        var e1x = positions[i1 * 3] - p0x, e1y = positions[i1 * 3 + 1] - p0y, e1z = positions[i1 * 3 + 2] - p0z;
        var e2x = positions[i2 * 3] - p0x, e2y = positions[i2 * 3 + 1] - p0y, e2z = positions[i2 * 3 + 2] - p0z;
        var du1 = uvs[i1 * 2] - uvs[i0 * 2], dv1 = uvs[i1 * 2 + 1] - uvs[i0 * 2 + 1];
        var du2 = uvs[i2 * 2] - uvs[i0 * 2], dv2 = uvs[i2 * 2 + 1] - uvs[i0 * 2 + 1];
        var det = du1 * dv2 - du2 * dv1;
        if (Math.abs(det) > 1e-8) {
          var invDet = 1.0 / det;
          var sdirX = (dv2 * e1x - dv1 * e2x) * invDet;
          var sdirY = (dv2 * e1y - dv1 * e2y) * invDet;
          var sdirZ = (dv2 * e1z - dv1 * e2z) * invDet;
          var tdirX = (du1 * e2x - du2 * e1x) * invDet;
          var tdirY = (du1 * e2y - du2 * e1y) * invDet;
          var tdirZ = (du1 * e2z - du2 * e1z) * invDet;
          tanAccum[i0 * 3] += sdirX; tanAccum[i0 * 3 + 1] += sdirY; tanAccum[i0 * 3 + 2] += sdirZ;
          tanAccum[i1 * 3] += sdirX; tanAccum[i1 * 3 + 1] += sdirY; tanAccum[i1 * 3 + 2] += sdirZ;
          tanAccum[i2 * 3] += sdirX; tanAccum[i2 * 3 + 1] += sdirY; tanAccum[i2 * 3 + 2] += sdirZ;
          bitanAccum[i0 * 3] += tdirX; bitanAccum[i0 * 3 + 1] += tdirY; bitanAccum[i0 * 3 + 2] += tdirZ;
          bitanAccum[i1 * 3] += tdirX; bitanAccum[i1 * 3 + 1] += tdirY; bitanAccum[i1 * 3 + 2] += tdirZ;
          bitanAccum[i2 * 3] += tdirX; bitanAccum[i2 * 3 + 1] += tdirY; bitanAccum[i2 * 3 + 2] += tdirZ;
        }
      }
    }

    for (var k = 0; k < vCount; k++) {
      var nkx = normals[k * 3], nky = normals[k * 3 + 1], nkz = normals[k * 3 + 2];
      var tkx = tanAccum[k * 3], tky = tanAccum[k * 3 + 1], tkz = tanAccum[k * 3 + 2];
      var bkx = bitanAccum[k * 3], bky = bitanAccum[k * 3 + 1], bkz = bitanAccum[k * 3 + 2];
      var dotNT = nkx * tkx + nky * tky + nkz * tkz;
      tkx -= nkx * dotNT;
      tky -= nky * dotNT;
      tkz -= nkz * dotNT;
      var len = Math.sqrt(tkx * tkx + tky * tky + tkz * tkz);
      var handedness = 1.0;
      if (len < 1e-6) {
        // Pole / degenerate UV fallback orthogonal to vertex normal
        var ax = Math.abs(nky) > 0.92 ? 1.0 : 0.0;
        var ay = Math.abs(nky) > 0.92 ? 0.0 : 1.0;
        var az = 0.0;
        tkx = ay * nkz - az * nky;
        tky = az * nkx - ax * nkz;
        tkz = ax * nky - ay * nkx;
        len = Math.sqrt(tkx * tkx + tky * tky + tkz * tkz) || 1.0;
      } else if (bkx * bkx + bky * bky + bkz * bkz > 1e-12) {
        var cx = nky * tkz - nkz * tky;
        var cy = nkz * tkx - nkx * tkz;
        var cz = nkx * tky - nky * tkx;
        handedness = (cx * bkx + cy * bky + cz * bkz) < 0.0 ? -1.0 : 1.0;
      }
      tangents[k * 4] = tkx / len;
      tangents[k * 4 + 1] = tky / len;
      tangents[k * 4 + 2] = tkz / len;
      tangents[k * 4 + 3] = handedness;
    }
    return tangents;
  }

  function buildCalibratedLoftGeometry(BABYLON, scene, name, rawRings, options) {
    var opts = options || {};
    var workRings = rawRings.slice();
    var workSliceColors = (opts.ringColors || []).slice();

    // Close open terminal ends into smooth rounded manifold domes unless explicitly disabled
    if (opts.capEnds !== false && workRings.length >= 2) {
      var firstInfo = computeRingCentroidAndRadius(BABYLON, workRings[0]);
      var secondInfo = computeRingCentroidAndRadius(BABYLON, workRings[1]);
      if (firstInfo.avgRadius > 0.0018) {
        var startCap = makeRoundedCapRings(BABYLON, workRings[0], secondInfo.center, 0.00035);
        workRings.unshift(startCap.poleRing, startCap.midRing);
        if (workSliceColors.length > 0) workSliceColors.unshift(workSliceColors[0], workSliceColors[0]);
      }
      var lastIdx = workRings.length - 1;
      var lastInfo = computeRingCentroidAndRadius(BABYLON, workRings[lastIdx]);
      var prevInfo = computeRingCentroidAndRadius(BABYLON, workRings[lastIdx - 1]);
      if (lastInfo.avgRadius > 0.0018) {
        var endCap = makeRoundedCapRings(BABYLON, workRings[lastIdx], prevInfo.center, 0.00035);
        workRings.push(endCap.midRing, endCap.poleRing);
        if (workSliceColors.length > 0) {
          var endCol = workSliceColors[workSliceColors.length - 1];
          workSliceColors.push(endCol, endCol);
        }
      }
    }

    var mesh = BABYLON.MeshBuilder.CreateRibbon(name, {
      pathArray: workRings,
      closePath: true,
      closeArray: false,
      sideOrientation: BABYLON.Mesh.FRONTSIDE,
      updatable: true
    }, scene);
    mesh.sideOrientation = BABYLON.Mesh.FRONTSIDE;

    var positions = mesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
    var indices = mesh.getIndices();
    var normals = mesh.getVerticesData(BABYLON.VertexBuffer.NormalKind) || new Float32Array(positions.length);
    BABYLON.VertexData.ComputeNormals(positions, indices, normals);

    var numSlices = workRings.length;
    var totalVerts = (positions.length / 3) | 0;
    var ringStride = Math.round(totalVerts / numSlices);

    // Verify outward normal orientation against slice centroids; flip triangle winding if inward
    var sliceCenters = [];
    for (var s = 0; s < numSlices; s++) {
      sliceCenters.push(computeRingCentroidAndRadius(BABYLON, workRings[s]).center);
    }

    var outwardDotSum = 0.0;
    for (var vi = 0; vi < totalVerts; vi++) {
      var sIdx = Math.min(numSlices - 1, Math.floor(vi / ringStride));
      var sc = sliceCenters[sIdx];
      var rx = positions[vi * 3] - sc.x;
      var ry = positions[vi * 3 + 1] - sc.y;
      var rz = positions[vi * 3 + 2] - sc.z;
      var rLen = Math.sqrt(rx * rx + ry * ry + rz * rz);
      if (rLen > 0.002) {
        outwardDotSum += (normals[vi * 3] * rx + normals[vi * 3 + 1] * ry + normals[vi * 3 + 2] * rz) / rLen;
      }
    }

    if (outwardDotSum < 0.0) {
      var flipped = indices.slice ? indices.slice() : Array.from(indices);
      for (var ti = 0; ti + 2 < flipped.length; ti += 3) {
        var tmp = flipped[ti + 1];
        flipped[ti + 1] = flipped[ti + 2];
        flipped[ti + 2] = tmp;
      }
      indices = flipped;
      mesh.setIndices(indices);
      BABYLON.VertexData.ComputeNormals(positions, indices, normals);
    }

    // Weld seam normals where closePath duplicates the first ring vertex at ringStride - 1
    for (var sr = 0; sr < numSlices; sr++) {
      var iStart = sr * ringStride;
      var iEnd = iStart + ringStride - 1;
      if (iEnd < totalVerts) {
        var dx = positions[iStart * 3] - positions[iEnd * 3];
        var dy = positions[iStart * 3 + 1] - positions[iEnd * 3 + 1];
        var dz = positions[iStart * 3 + 2] - positions[iEnd * 3 + 2];
        if (dx * dx + dy * dy + dz * dz < 1e-7) {
          var mx = normals[iStart * 3] + normals[iEnd * 3];
          var my = normals[iStart * 3 + 1] + normals[iEnd * 3 + 1];
          var mz = normals[iStart * 3 + 2] + normals[iEnd * 3 + 2];
          var ml = Math.sqrt(mx * mx + my * my + mz * mz) || 1.0;
          normals[iStart * 3] = normals[iEnd * 3] = mx / ml;
          normals[iStart * 3 + 1] = normals[iEnd * 3 + 1] = my / ml;
          normals[iStart * 3 + 2] = normals[iEnd * 3 + 2] = mz / ml;
        }
      }
    }
    mesh.setVerticesData(BABYLON.VertexBuffer.NormalKind, normals, true);

    // Cylindrical/anatomical UVs (U around ring, V arc-length parameterized along slice progression)
    var sliceV = new Float32Array(numSlices);
    if (numSlices > 1) {
      var cumDist = 0.0;
      for (var sd = 1; sd < numSlices; sd++) {
        var stepD = BABYLON.Vector3.Distance(sliceCenters[sd], sliceCenters[sd - 1]);
        var rDiff = Math.abs(
          computeRingCentroidAndRadius(BABYLON, workRings[sd]).avgRadius -
          computeRingCentroidAndRadius(BABYLON, workRings[sd - 1]).avgRadius
        );
        cumDist += Math.max(1e-4, Math.sqrt(stepD * stepD + rDiff * rDiff));
        sliceV[sd] = cumDist;
      }
      if (cumDist > 1e-6) {
        for (var sn = 1; sn < numSlices; sn++) sliceV[sn] /= cumDist;
      }
    }
    var uvs = new Float32Array(totalVerts * 2);
    for (var sv = 0; sv < totalVerts; sv++) {
      var sliceI = Math.min(numSlices - 1, Math.floor(sv / ringStride));
      var ringJ = sv - sliceI * ringStride;
      uvs[sv * 2] = ringStride > 1 ? (ringJ / (ringStride - 1)) : 0.0;
      uvs[sv * 2 + 1] = sliceV[sliceI];
    }
    mesh.setVerticesData(BABYLON.VertexBuffer.UVKind, uvs, true);

    // Explicit tangent buffer derived from UV mesh topology (anisotropyRotation = pi/2 aligns bitangent with +V strand flow)
    var tangents = computeTangentAttribute(positions, normals, uvs, indices);
    // Weld seam tangents where closePath duplicates vertex 0 at ringStride - 1
    for (var st = 0; st < numSlices; st++) {
      var tStart = st * ringStride;
      var tEnd = tStart + ringStride - 1;
      if (tEnd < totalVerts) {
        var tmx = tangents[tStart * 4] + tangents[tEnd * 4];
        var tmy = tangents[tStart * 4 + 1] + tangents[tEnd * 4 + 1];
        var tmz = tangents[tStart * 4 + 2] + tangents[tEnd * 4 + 2];
        var tml = Math.sqrt(tmx * tmx + tmy * tmy + tmz * tmz) || 1.0;
        tangents[tStart * 4] = tangents[tEnd * 4] = tmx / tml;
        tangents[tStart * 4 + 1] = tangents[tEnd * 4 + 1] = tmy / tml;
        tangents[tStart * 4 + 2] = tangents[tEnd * 4 + 2] = tmz / tml;
        tangents[tEnd * 4 + 3] = tangents[tStart * 4 + 3];
      }
    }
    mesh.setVerticesData(BABYLON.VertexBuffer.TangentKind, tangents, true);

    // Linearize sRGB vertex colors (COLOR_0) before GPU upload -> 0.000 midtone linear error!
    var defaultCol = opts.defaultSrgbColor || new BABYLON.Color3(0.5, 0.5, 0.5);
    var colors = new Float32Array(totalVerts * 4);
    var bellyHighlight = opts.bellyHighlight || 0.0;
    var linUnderbelly = opts.underbellySrgbColor
      ? srgbColorToLinearColor3(BABYLON, opts.underbellySrgbColor)
      : new BABYLON.Color3(0.5, 0.5, 0.5);
    var heatmapBoneIdx = typeof opts.heatmapBoneIdx === 'number' ? opts.heatmapBoneIdx : -1;

    for (var ci = 0; ci < totalVerts; ci++) {
      var cSlice = Math.min(numSlices - 1, Math.floor(ci / ringStride));
      var rLin, gLin, bLin;
      if (opts.heatmapMode && heatmapBoneIdx >= 0) {
        var hue = (heatmapBoneIdx * 47) % 360;
        var hRgb = hslToRgb(hue / 360.0, 0.90, 0.52);
        rLin = srgbChannelToLinear(hRgb.r);
        gLin = srgbChannelToLinear(hRgb.g);
        bLin = srgbChannelToLinear(hRgb.b);
      } else {
        var srgbCol = workSliceColors[cSlice] || defaultCol;
        rLin = srgbChannelToLinear(srgbCol.r);
        gLin = srgbChannelToLinear(srgbCol.g);
        bLin = srgbChannelToLinear(srgbCol.b);
        if (bellyHighlight > 0.0 && positions[ci * 3 + 2] > 0.02) {
          var frontFactor = Math.min(1.0, (positions[ci * 3 + 2] - 0.02) * 5.2) * bellyHighlight;
          rLin = rLin + (linUnderbelly.r - rLin) * frontFactor;
          gLin = gLin + (linUnderbelly.g - gLin) * frontFactor;
          bLin = bLin + (linUnderbelly.b - bLin) * frontFactor;
        }
      }
      colors[ci * 4] = rLin;
      colors[ci * 4 + 1] = gLin;
      colors[ci * 4 + 2] = bLin;
      colors[ci * 4 + 3] = 1.0;
    }

    mesh.setVerticesData(BABYLON.VertexBuffer.ColorKind, colors, true);
    mesh.hasVertexAlpha = false;
    return {
      mesh: mesh,
      totalVerts: totalVerts,
      positions: positions
    };
  }

  function ensureMeshTangents(BABYLON, mesh) {
    if (!mesh || !mesh.getVerticesData) return mesh;
    var positions = mesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
    var normals = mesh.getVerticesData(BABYLON.VertexBuffer.NormalKind);
    if (!positions || !normals) return mesh;

    var uvs = mesh.getVerticesData(BABYLON.VertexBuffer.UVKind);
    if (!uvs) {
      var vCount = (positions.length / 3) | 0;
      uvs = new Float32Array(vCount * 2);
      for (var i = 0; i < vCount; i++) {
        uvs[i * 2] = Math.atan2(positions[i * 3], positions[i * 3 + 2]) / (Math.PI * 2.0) + 0.5;
        uvs[i * 2 + 1] = positions[i * 3 + 1] * 2.0 + 0.5;
      }
      mesh.setVerticesData(BABYLON.VertexBuffer.UVKind, uvs, true);
    }

    if (!mesh.getVerticesData(BABYLON.VertexBuffer.TangentKind)) {
      var tangents = computeTangentAttribute(positions, normals, uvs, mesh.getIndices());
      mesh.setVerticesData(BABYLON.VertexBuffer.TangentKind, tangents, true);
    }
    return mesh;
  }

  /**
   * Studio drop-in replacement for createOrganicLoftMesh:
   * - Applies interior Laplacian ring smoothing
   * - Builds a closed, watertight FRONTSIDE ribbon with verified outward normal winding
   * - Generates cylindrical UVs + explicit TANGENT vec4 attributes for KHR_materials_anisotropy
   * - Converts sRGB vertex countershading to exact IEC 61966-2-1 linear space before uploading COLOR_0
   */
  function createStudioLoftMesh(BABYLON, scene, name, rings, stateColors, options) {
    var opts = options || {};
    var ringLen = rings[0].length;
    var smoothPasses = typeof opts.smoothPasses === 'number' ? opts.smoothPasses : 2;
    var workRings = rings.map(function (r) {
      return r.map(function (v) { return v.clone(); });
    });

    for (var pass = 0; pass < smoothPasses; pass++) {
      var nextRings = workRings.map(function (r) {
        return r.map(function (v) { return v.clone(); });
      });
      for (var i = 1; i < workRings.length - 1; i++) {
        for (var j = 0; j < ringLen; j++) {
          var jPrev = (j - 1 + ringLen) % ringLen;
          var jNext = (j + 1) % ringLen;
          var avg = workRings[i - 1][j]
            .add(workRings[i + 1][j])
            .add(workRings[i][jPrev])
            .add(workRings[i][jNext])
            .scale(0.25);
          nextRings[i][j] = BABYLON.Vector3.Lerp(workRings[i][j], avg, 0.28);
        }
      }
      workRings = nextRings;
    }

    var built = buildCalibratedLoftGeometry(BABYLON, scene, name, workRings, {
      capEnds: opts.capEnds !== false
    });
    var mesh = built.mesh;
    var positions = built.positions;
    var totalVerts = built.totalVerts;
    var vertsPerRing = ringLen + 1;
    var numRings = Math.max(1, Math.round(totalVerts / vertsPerRing));

    var colorsObj = stateColors || {};
    var linPrimary = srgbHexToLinearRGB(opts.baseHex || colorsObj.primary || '#6b4c33');
    var linSecondary = srgbHexToLinearRGB(colorsObj.secondary || '#a3805c');
    var linAccent = srgbHexToLinearRGB(colorsObj.accent || '#3b2314');

    // Solid-albedo materials (secondary, accent, claws, visor) already encode baseColorFactor in albedoColor;
    // keep COLOR_0 = [1, 1, 1, 1] on them so albedoColor is not multiplied by primary coat color.
    var targetMat = opts.material || null;
    var useSolidMaterialAlbedo = false;
    if (targetMat && targetMat.albedoColor && opts.useCoatVertexColors !== true) {
      var ac = targetMat.albedoColor;
      if (Math.abs(ac.r - 1.0) > 1e-4 || Math.abs(ac.g - 1.0) > 1e-4 || Math.abs(ac.b - 1.0) > 1e-4) {
        useSolidMaterialAlbedo = true;
      }
    }

    var colors = new Float32Array(totalVerts * 4);
    for (var v = 0; v < totalVerts; v++) {
      if (useSolidMaterialAlbedo) {
        colors[v * 4] = 1.0;
        colors[v * 4 + 1] = 1.0;
        colors[v * 4 + 2] = 1.0;
        colors[v * 4 + 3] = 1.0;
        continue;
      }

      var px = positions[v * 3];
      var py = positions[v * 3 + 1];
      var pz = positions[v * 3 + 2];
      var ringIdx = Math.floor(v / vertsPerRing);
      var vNorm = ringIdx / Math.max(1, numRings - 1);

      var rLin = linPrimary.r;
      var gLin = linPrimary.g;
      var bLin = linPrimary.b;

      if (opts.ventralCountershade) {
        var frontFactor = clamp01((pz / (opts.maxZ || 0.16) - 0.15) * 1.35);
        var centerFactor = Math.max(0, 1.0 - Math.abs(px) / (opts.ventralWidth || 0.15));
        var bellyBlend = frontFactor * centerFactor * (opts.ventralStrength !== undefined ? opts.ventralStrength : 0.88);
        rLin += (linSecondary.r - rLin) * bellyBlend;
        gLin += (linSecondary.g - gLin) * bellyBlend;
        bLin += (linSecondary.b - bLin) * bellyBlend;
      }

      if (opts.undersideCountershade) {
        var underFactor = clamp01((-py / 0.10 + 0.2) * 0.85) * 0.75;
        rLin += (linSecondary.r - rLin) * underFactor;
        gLin += (linSecondary.g - gLin) * underFactor;
        bLin += (linSecondary.b - bLin) * underFactor;
      }

      if (opts.tipAccentStart !== undefined) {
        var denom = Math.max(1e-4, 1.0 - opts.tipAccentStart);
        var tipT = clamp01((vNorm - opts.tipAccentStart) / denom) * (opts.tipStrength !== undefined ? opts.tipStrength : 0.9);
        var tipLin = opts.tipUseSecondary ? linSecondary : linAccent;
        rLin += (tipLin.r - rLin) * tipT;
        gLin += (tipLin.g - gLin) * tipT;
        bLin += (tipLin.b - bLin) * tipT;
      }

      colors[v * 4] = rLin;
      colors[v * 4 + 1] = gLin;
      colors[v * 4 + 2] = bLin;
      colors[v * 4 + 3] = 1.0;
    }

    mesh.setVerticesData(BABYLON.VertexBuffer.ColorKind, colors, true);
    mesh.hasVertexAlpha = false;
    mesh.metadata = {
      coatColors: colors,
      isClosedFrontsideLoft: true,
      allowCyberBloom: false
    };
    return mesh;
  }

  function linearizeLoftVertexColors(BABYLON, mesh, material, options) {
    if (!mesh || !mesh.getVerticesData) return mesh;
    var opts = options || {};
    var src = opts.sourceColors || mesh.getVerticesData(BABYLON.VertexBuffer.ColorKind);
    if (!src || !src.length) return mesh;

    var useSolidMaterialAlbedo = false;
    if (material && material.albedoColor && opts.useCoatVertexColors !== true) {
      var ac = material.albedoColor;
      if (Math.abs(ac.r - 1.0) > 1e-4 || Math.abs(ac.g - 1.0) > 1e-4 || Math.abs(ac.b - 1.0) > 1e-4) {
        useSolidMaterialAlbedo = true;
      }
    }

    var count = Math.floor(src.length / 4);
    var linear = new Float32Array(count * 4);
    for (var i = 0; i < count; i++) {
      if (useSolidMaterialAlbedo) {
        linear[i * 4] = 1.0;
        linear[i * 4 + 1] = 1.0;
        linear[i * 4 + 2] = 1.0;
        linear[i * 4 + 3] = 1.0;
      } else {
        linear[i * 4] = srgbChannelToLinear(src[i * 4]);
        linear[i * 4 + 1] = srgbChannelToLinear(src[i * 4 + 1]);
        linear[i * 4 + 2] = srgbChannelToLinear(src[i * 4 + 2]);
        linear[i * 4 + 3] = src[i * 4 + 3] !== undefined ? src[i * 4 + 3] : 1.0;
      }
    }
    if (!opts.skipVertexUpload) {
      var hasBuf = typeof mesh.isVerticesDataPresent === 'function'
        ? mesh.isVerticesDataPresent(BABYLON.VertexBuffer.ColorKind)
        : !!mesh.getVerticesData(BABYLON.VertexBuffer.ColorKind);
      if (opts.preferUpdate && hasBuf && typeof mesh.updateVerticesData === 'function') {
        mesh.updateVerticesData(BABYLON.VertexBuffer.ColorKind, linear, true);
      } else {
        mesh.setVerticesData(BABYLON.VertexBuffer.ColorKind, linear, true);
      }
    }
    mesh.hasVertexAlpha = false;
    mesh.metadata = mesh.metadata || {};
    mesh.metadata.coatColors = linear;
    mesh.metadata.isClosedFrontsideLoft = true;
    mesh.metadata.allowCyberBloom = false;
    return mesh;
  }

  // =========================================================================
  // 7. Composite Eyes (iris_sclera_ball + 1.376 IOR cornea_shell)
  // =========================================================================

  function buildCompositeEyePair(BABYLON, scene, options) {
    var opts = options || {};
    var sides = [1, -1]; // +X = Left (L), -X = Right (R) in AnthroForge rig space
    var eyeX = opts.eyeX || opts.eyeSpacing || 0.078;
    var eyeY = opts.eyeY || 0.092;
    var eyeZ = opts.eyeZ || 0.105;
    var baseDiam = opts.eyeRadius ? opts.eyeRadius * 2.0 : (opts.eyeR ? opts.eyeR * 2.0 : null);
    var diamX = opts.diameterX || baseDiam || 0.064;
    var diamY = opts.diameterY || baseDiam || 0.068;
    var diamZ = opts.diameterZ || baseDiam || 0.054;
    var yaw = typeof opts.yaw === 'number' ? opts.yaw : 0.22;
    var corneaScale = MATERIALS_MANIFEST.records.eye.layers.cornea_shell.radius_multiplier;
    var fallbackGroup = opts.avatarMeshGroup || null;
    var attachFn = opts.attachPartMesh || function (m, _bone, mat) {
      m.material = mat;
      if (fallbackGroup) fallbackGroup.push(m);
      return m;
    };
    var materials = opts.materials;
    var created = [];

    for (var i = 0; i < sides.length; i++) {
      var s = sides[i];
      var sideTag = s > 0 ? 'L' : 'R';

      // 1) Inner pigmented iris + sclera ball with anterior pole (+Y -> +Z) rotated first, then socket-fitted
      var irisBall = BABYLON.MeshBuilder.CreateSphere('eyeIris_' + sideTag, {
        diameter: 1.0,
        segments: 20,
        sideOrientation: BABYLON.Mesh.FRONTSIDE
      }, scene);
      irisBall.rotation.x = Math.PI * 0.5;
      irisBall.bakeCurrentTransformIntoVertices();
      irisBall.scaling.set(diamX, diamY, diamZ);
      irisBall.rotation.y = s * yaw;
      irisBall.position.set(s * eyeX, eyeY, eyeZ);
      irisBall.bakeCurrentTransformIntoVertices();
      ensureMeshTangents(BABYLON, irisBall);
      irisBall.metadata = {
        eyeRole: 'iris_sclera_ball',
        allowCyberBloom: false,
        eyeSpec: {
          rx: diamX * 0.5,
          ry: diamY * 0.5,
          rz: diamZ * 0.5,
          rotY: s * yaw,
          localCenter: new BABYLON.Vector3(s * eyeX, eyeY, eyeZ)
        }
      };
      attachFn(irisBall, 'Head', materials.eyeIris);

      // 2) Outer 1.376 IOR refractive cornea shell (1.045x radius + slight anterior corneal dome bulge)
      var corneaShell = BABYLON.MeshBuilder.CreateSphere('eyeCornea_' + sideTag, {
        diameter: 1.0,
        segments: 20,
        sideOrientation: BABYLON.Mesh.FRONTSIDE
      }, scene);
      corneaShell.rotation.x = Math.PI * 0.5;
      corneaShell.bakeCurrentTransformIntoVertices();
      corneaShell.scaling.set(diamX * corneaScale, diamY * corneaScale, diamZ * corneaScale);
      corneaShell.rotation.y = s * yaw;
      corneaShell.position.set(s * eyeX, eyeY, eyeZ + diamZ * 0.012);
      corneaShell.bakeCurrentTransformIntoVertices();
      ensureMeshTangents(BABYLON, corneaShell);
      corneaShell.metadata = { eyeRole: 'cornea_shell', ior: 1.376, allowCyberBloom: false };
      attachFn(corneaShell, 'Head', materials.eyeCornea);

      created.push(irisBall, corneaShell);
    }
    return created;
  }

  // =========================================================================
  // 8. Budgeted Skinned Fur (1 Draw Call Mobile / <= 3 Calls, <= 8 Layers Desktop)
  // =========================================================================

  function mergeSkinnedMeshes(BABYLON, scene, name, sourceMeshes, material, skeleton) {
    var valid = (sourceMeshes || []).filter(function (m) {
      return m && m.getTotalVertices && m.getTotalVertices() > 0;
    });
    if (!valid.length) return null;

    var totalVerts = 0;
    var totalIndices = 0;
    var parts = [];

    for (var i = 0; i < valid.length; i++) {
      var m = valid[i];
      var pos = m.getVerticesData(BABYLON.VertexBuffer.PositionKind);
      var nrm = m.getVerticesData(BABYLON.VertexBuffer.NormalKind);
      var uvs = m.getVerticesData(BABYLON.VertexBuffer.UVKind);
      var tan = m.getVerticesData(BABYLON.VertexBuffer.TangentKind);
      var col = m.getVerticesData(BABYLON.VertexBuffer.ColorKind);
      var jnt = m.getVerticesData(BABYLON.VertexBuffer.MatricesIndicesKind);
      var wgt = m.getVerticesData(BABYLON.VertexBuffer.MatricesWeightsKind);
      var idx = m.getIndices();
      var vc = (pos.length / 3) | 0;
      parts.push({ pos: pos, nrm: nrm, uvs: uvs, tan: tan, col: col, jnt: jnt, wgt: wgt, idx: idx, vc: vc });
      totalVerts += vc;
      totalIndices += idx.length;
    }

    var mPos = new Float32Array(totalVerts * 3);
    var mNrm = new Float32Array(totalVerts * 3);
    var mUvs = new Float32Array(totalVerts * 2);
    var mTan = new Float32Array(totalVerts * 4);
    var mCol = new Float32Array(totalVerts * 4);
    var mJnt = new Float32Array(totalVerts * 4);
    var mWgt = new Float32Array(totalVerts * 4);
    var mIdx = totalVerts > 65535 ? new Uint32Array(totalIndices) : new Uint16Array(totalIndices);

    var vOff = 0, iOff = 0;
    for (var p = 0; p < parts.length; p++) {
      var part = parts[p];
      mPos.set(part.pos, vOff * 3);
      if (part.nrm) mNrm.set(part.nrm, vOff * 3);
      if (part.uvs) mUvs.set(part.uvs, vOff * 2);
      if (part.tan) {
        mTan.set(part.tan, vOff * 4);
      } else {
        var fallbackTan = computeTangentAttribute(part.pos, part.nrm || mNrm.subarray(vOff * 3, (vOff + part.vc) * 3), part.uvs);
        mTan.set(fallbackTan, vOff * 4);
      }
      if (part.col) {
        mCol.set(part.col, vOff * 4);
      } else {
        for (var c = 0; c < part.vc; c++) {
          mCol[(vOff + c) * 4] = 1;
          mCol[(vOff + c) * 4 + 1] = 1;
          mCol[(vOff + c) * 4 + 2] = 1;
          mCol[(vOff + c) * 4 + 3] = 1;
        }
      }
      if (part.jnt) mJnt.set(part.jnt, vOff * 4);
      if (part.wgt) mWgt.set(part.wgt, vOff * 4);

      for (var k = 0; k < part.idx.length; k++) {
        mIdx[iOff + k] = part.idx[k] + vOff;
      }
      vOff += part.vc;
      iOff += part.idx.length;
    }

    var merged = new BABYLON.Mesh(name, scene);
    merged.sideOrientation = BABYLON.Mesh.FRONTSIDE;
    var vd = new BABYLON.VertexData();
    vd.positions = mPos;
    vd.normals = mNrm;
    vd.uvs = mUvs;
    vd.tangents = mTan;
    vd.colors = mCol;
    vd.matricesIndices = mJnt;
    vd.matricesWeights = mWgt;
    vd.indices = mIdx;
    vd.applyToMesh(merged, true);

    merged.hasVertexAlpha = false;
    merged.material = material;
    if (skeleton) {
      merged.skeleton = skeleton;
      merged.numBoneInfluencers = 4;
    }
    return merged;
  }

  function buildExtrudedSkinnedShellMesh(BABYLON, scene, name, sourceMeshes, layerCount, furLength, material, skeleton, paletteOpts) {
    var valid = (sourceMeshes || []).filter(function (m) {
      return m && m.getTotalVertices && m.getTotalVertices() > 0;
    });
    if (!valid.length || layerCount <= 0) return null;

    var baseVerts = 0, baseIndices = 0;
    var sources = [];
    for (var i = 0; i < valid.length; i++) {
      var m = valid[i];
      var pos = m.getVerticesData(BABYLON.VertexBuffer.PositionKind);
      var nrm = m.getVerticesData(BABYLON.VertexBuffer.NormalKind);
      var uvs = m.getVerticesData(BABYLON.VertexBuffer.UVKind);
      var tan = m.getVerticesData(BABYLON.VertexBuffer.TangentKind) || computeTangentAttribute(pos, nrm, uvs);
      var col = m.getVerticesData(BABYLON.VertexBuffer.ColorKind);
      var jnt = m.getVerticesData(BABYLON.VertexBuffer.MatricesIndicesKind);
      var wgt = m.getVerticesData(BABYLON.VertexBuffer.MatricesWeightsKind);
      var idx = m.getIndices();
      var vc = (pos.length / 3) | 0;
      sources.push({ pos: pos, nrm: nrm, uvs: uvs, tan: tan, col: col, jnt: jnt, wgt: wgt, idx: idx, vc: vc });
      baseVerts += vc;
      baseIndices += idx.length;
    }

    var totalVerts = baseVerts * layerCount;
    var totalIndices = baseIndices * layerCount;
    var sPos = new Float32Array(totalVerts * 3);
    var sNrm = new Float32Array(totalVerts * 3);
    var sUvs = new Float32Array(totalVerts * 2);
    var sTan = new Float32Array(totalVerts * 4);
    var sCol = new Float32Array(totalVerts * 4);
    var sJnt = new Float32Array(totalVerts * 4);
    var sWgt = new Float32Array(totalVerts * 4);
    var sIdx = totalVerts > 65535 ? new Uint32Array(totalIndices) : new Uint16Array(totalIndices);

    var pOpts = paletteOpts || {};
    var tipLin = srgbHexToLinearRGB(pOpts.tipHex || '#a3805c');
    var alphaCutoff = 0.45;
    var bendStrength = typeof pOpts.bend === 'number' ? pOpts.bend : 0.28;

    var vCursor = 0, iCursor = 0;
    for (var layer = 1; layer <= layerCount; layer++) {
      var t = layer / layerCount;
      var extrude = furLength * t;
      var droop = furLength * bendStrength * t * t;
      // Root AO darkening -> warm guard-hair tip tint
      var rootAo = 0.58 + 0.42 * t;
      var tipBlend = Math.pow(t, 1.25) * 0.48;
      // Taper threshold: inner shells keep most strands; outer shells require taller strand alpha values
      var reqTipHeight = 0.47 + 0.50 * Math.pow(t, 0.92);
      var alphaScale = clamp01(alphaCutoff / reqTipHeight);

      for (var s = 0; s < sources.length; s++) {
        var src = sources[s];
        for (var v = 0; v < src.vc; v++) {
          var dstV = vCursor + v;
          var px = src.pos[v * 3], py = src.pos[v * 3 + 1], pz = src.pos[v * 3 + 2];
          var nx = src.nrm[v * 3], ny = src.nrm[v * 3 + 1], nz = src.nrm[v * 3 + 2];
          var tx = src.tan[v * 4], ty = src.tan[v * 4 + 1], tz = src.tan[v * 4 + 2];

          var uCoord = src.uvs ? src.uvs[v * 2] : 0.0;
          var vCoord = src.uvs ? src.uvs[v * 2 + 1] : 0.5;
          // Feather shell extrusion & cutout alpha at pole-cap ends (v=0 / v=1) so fur tapers smoothly into body seams without flat cap discs
          var startTaper = clamp01(vCoord / 0.16);
          startTaper = startTaper * startTaper * (3.0 - 2.0 * startTaper);
          var endTaper = clamp01((1.0 - vCoord) / 0.14);
          endTaper = endTaper * endTaper * (3.0 - 2.0 * endTaper);
          var seamFeather = startTaper * endTaper;
          var localExtrude = extrude * seamFeather;
          var localDroop = droop * seamFeather;
          var poleClip = (vCoord <= 0.004 || vCoord >= 0.996) ? 0.0 : (0.55 + 0.45 * seamFeather);

          // Extrude outward along bind-pose vertex normal + quadratic gravity/flow droop
          sPos[dstV * 3] = px + nx * localExtrude + tx * localDroop * 0.25;
          sPos[dstV * 3 + 1] = py + ny * localExtrude - localDroop * 0.85;
          sPos[dstV * 3 + 2] = pz + nz * localExtrude + tz * localDroop * 0.25;

          sNrm[dstV * 3] = nx;
          sNrm[dstV * 3 + 1] = ny;
          sNrm[dstV * 3 + 2] = nz;

          sUvs[dstV * 2] = uCoord;
          sUvs[dstV * 2 + 1] = vCoord;

          sTan[dstV * 4] = tx;
          sTan[dstV * 4 + 1] = ty;
          sTan[dstV * 4 + 2] = tz;
          sTan[dstV * 4 + 3] = 1.0;

          var baseR = src.col ? src.col[v * 4] : 0.25;
          var baseG = src.col ? src.col[v * 4 + 1] : 0.18;
          var baseB = src.col ? src.col[v * 4 + 2] : 0.12;
          var shR = (baseR * (1.0 - tipBlend) + tipLin.r * tipBlend) * rootAo;
          var shG = (baseG * (1.0 - tipBlend) + tipLin.g * tipBlend) * rootAo;
          var shB = (baseB * (1.0 - tipBlend) + tipLin.b * tipBlend) * rootAo;

          sCol[dstV * 4] = shR;
          sCol[dstV * 4 + 1] = shG;
          sCol[dstV * 4 + 2] = shB;
          sCol[dstV * 4 + 3] = alphaScale * poleClip;

          if (src.jnt) {
            sJnt[dstV * 4] = src.jnt[v * 4];
            sJnt[dstV * 4 + 1] = src.jnt[v * 4 + 1];
            sJnt[dstV * 4 + 2] = src.jnt[v * 4 + 2];
            sJnt[dstV * 4 + 3] = src.jnt[v * 4 + 3];
          }
          if (src.wgt) {
            sWgt[dstV * 4] = src.wgt[v * 4];
            sWgt[dstV * 4 + 1] = src.wgt[v * 4 + 1];
            sWgt[dstV * 4 + 2] = src.wgt[v * 4 + 2];
            sWgt[dstV * 4 + 3] = src.wgt[v * 4 + 3];
          }
        }

        for (var k = 0; k < src.idx.length; k++) {
          sIdx[iCursor + k] = src.idx[k] + vCursor;
        }
        vCursor += src.vc;
        iCursor += src.idx.length;
      }
    }

    var shellMesh = new BABYLON.Mesh(name, scene);
    shellMesh.sideOrientation = BABYLON.Mesh.FRONTSIDE;
    var vd = new BABYLON.VertexData();
    vd.positions = sPos;
    vd.normals = sNrm;
    vd.uvs = sUvs;
    vd.tangents = sTan;
    vd.colors = sCol;
    vd.matricesIndices = sJnt;
    vd.matricesWeights = sWgt;
    vd.indices = sIdx;
    vd.applyToMesh(shellMesh, true);

    // hasVertexAlpha = false keeps PBRMaterial in ALPHATEST (MASK) mode while still multiplying COLOR_0.a into alpha!
    shellMesh.hasVertexAlpha = false;
    shellMesh.material = material;
    shellMesh.isPickable = false;
    if (skeleton) {
      shellMesh.skeleton = skeleton;
      shellMesh.numBoneInfluencers = 4;
    }

    // Pad bounding info slightly so skeletal pose deformation never frustum-clips outer shells (NEVER freezeWorldMatrix!)
    var bi = shellMesh.getBoundingInfo();
    if (bi) {
      var pad = new BABYLON.Vector3(furLength * 3.0 + 0.15, furLength * 3.0 + 0.15, furLength * 3.0 + 0.15);
      shellMesh.setBoundingInfo(new BABYLON.BoundingInfo(bi.boundingBox.minimum.subtract(pad), bi.boundingBox.maximum.add(pad)));
    }
    shellMesh.metadata = {
      isFurShell: true,
      shellLayers: layerCount,
      furLength: furLength,
      allowCyberBloom: false
    };
    return shellMesh;
  }

  /**
   * Consolidates ruff + tail fur surfaces into budgeted skinned PBR draw calls:
   * - Mobile (webgl_mobile): 0 shell layers, 1 merged skinned fur coat mesh => 1 fur draw call!
   * - Desktop (desktop_glb): 1 merged skinned fur coat mesh + up to 2 skinned ALPHATEST shell meshes
   *   (ruffFurShells + tailFurShells, <= 8 layers each) => <= 3 fur draw calls!
   * Never calls freezeWorldMatrix(); deforms live with all 36 joints.
   */
  function buildBudgetedFurSystem(BABYLON, scene, options) {
    var opts = options || {};
    var budget = detectFurPlatformTier(opts.budgetOptions);
    var finish = (opts.finish || 'fur');
    var ruffSources = (opts.ruffMeshes || []).filter(Boolean);
    var tailSources = (opts.tailMeshes || []).filter(Boolean);
    var allFurSources = ruffSources.concat(tailSources);
    var skeleton = opts.skeleton;
    var materials = opts.materials;
    var avatarMeshGroup = opts.avatarMeshGroup || [];
    var registerShadowCaster = opts.registerShadowCaster || function () {};

    var createdMeshes = [];
    var shellMeshes = [];
    var furDrawCalls = 0;

    if (!allFurSources.length) {
      return {
        budget: budget,
        furDrawCalls: 0,
        shellLayers: 0,
        baseMesh: null,
        shellMeshes: [],
        allMeshes: []
      };
    }

    // Merge fur-zone base lofts into a single 36-joint skinned coat mesh -> 1 base fur draw call on both Mobile & Desktop!
    var baseMat = (finish === 'fur') ? materials.furCoat : materials.organicSkin;
    var furCoatBase = mergeSkinnedMeshes(BABYLON, scene, 'avatarFurCoatBase', allFurSources, baseMat, skeleton);

    // Remove temporary unmerged source lofts from avatarMeshGroup & dispose them cleanly
    for (var i = 0; i < allFurSources.length; i++) {
      var src = allFurSources[i];
      var grpIdx = avatarMeshGroup.indexOf(src);
      if (grpIdx !== -1) avatarMeshGroup.splice(grpIdx, 1);
    }

    if (furCoatBase) {
      furCoatBase.metadata = {
        slot: 'fur',
        isFurCoatBase: true,
        allowCyberBloom: false,
        defaultMaterial: baseMat,
        coatColors: furCoatBase.getVerticesData(BABYLON.VertexBuffer.ColorKind),
        matricesIndices: furCoatBase.getVerticesData(BABYLON.VertexBuffer.MatricesIndicesKind),
        matricesWeights: furCoatBase.getVerticesData(BABYLON.VertexBuffer.MatricesWeightsKind)
      };
      registerShadowCaster(furCoatBase, false);
      avatarMeshGroup.push(furCoatBase);
      createdMeshes.push(furCoatBase);
      if (finish === 'fur') furDrawCalls += 1;
    }

    // Build skinned cutout PBRMaterial fur shells ONLY on desktop_glb when finish === 'fur' and heatmap is off
    var activeShellLayers = 0;
    if (finish === 'fur' && !opts.heatmapMode && budget.shellsEnabled && budget.shellLayers > 0) {
      activeShellLayers = Math.min(budget.shellLayers, budget.shellLayersMax);
      var ruffAmount = typeof opts.ruffAmount === 'number' ? opts.ruffAmount : 0.45;
      var tailSize = typeof opts.tailSize === 'number' ? opts.tailSize : 1.0;

      if (ruffSources.length > 0 && furDrawCalls < budget.maxFurDrawCalls) {
        var ruffLen = 0.016 + ruffAmount * 0.024;
        var ruffShell = buildExtrudedSkinnedShellMesh(
          BABYLON, scene, 'ruffFurShells', ruffSources, activeShellLayers, ruffLen,
          materials.furCard, skeleton, { tipHex: opts.tipHex, bend: 0.30 }
        );
        if (ruffShell) {
          ruffShell.metadata = ruffShell.metadata || {};
          ruffShell.metadata.slot = 'fur';
          registerShadowCaster(ruffShell, false);
          avatarMeshGroup.push(ruffShell);
          createdMeshes.push(ruffShell);
          shellMeshes.push(ruffShell);
          furDrawCalls += 1;
        }
      }

      if (tailSources.length > 0 && furDrawCalls < budget.maxFurDrawCalls) {
        var tailLen = 0.018 + Math.min(1.4, tailSize) * 0.014;
        var tailShell = buildExtrudedSkinnedShellMesh(
          BABYLON, scene, 'tailFurShells', tailSources, activeShellLayers, tailLen,
          materials.furCard, skeleton, { tipHex: opts.tipHex, bend: 0.24 }
        );
        if (tailShell) {
          tailShell.metadata = tailShell.metadata || {};
          tailShell.metadata.slot = 'fur';
          registerShadowCaster(tailShell, false);
          avatarMeshGroup.push(tailShell);
          createdMeshes.push(tailShell);
          shellMeshes.push(tailShell);
          furDrawCalls += 1;
        }
      }
    }

    // Now safe to dispose temporary source meshes after extracting both base & shell vertex streams
    for (var d = 0; d < allFurSources.length; d++) {
      allFurSources[d].dispose(false, false);
    }

    return {
      budget: budget,
      furDrawCalls: furDrawCalls,
      shellLayers: activeShellLayers,
      baseMesh: furCoatBase,
      shellMeshes: shellMeshes,
      allMeshes: createdMeshes
    };
  }

  // =========================================================================
  // 9. Export Validation Helper for GLTF2Export.GLBAsync Binary Inspection
  // =========================================================================

  function validateExportedGlbBuffer(arrayBuffer, expectedJointCount, expectedSkinnedCount) {
    var dv = new DataView(arrayBuffer);
    if (dv.getUint32(0, true) !== 0x46546C67) {
      throw new Error('Invalid GLB magic header');
    }
    var jsonLen = dv.getUint32(12, true);
    var gj = JSON.parse(new TextDecoder().decode(new Uint8Array(arrayBuffer, 20, jsonLen)));
    var binOffset = 20 + jsonLen + 8;

    var checks = [];
    var skins = gj.skins || [];
    checks.push({
      name: 'skin present',
      ok: skins.length >= 1
    });
    checks.push({
      name: 'skin joints == ' + expectedJointCount,
      ok: skins.length >= 1 && (skins[0].joints || []).length === expectedJointCount,
      detail: skins.length ? String((skins[0].joints || []).length) : '0'
    });
    checks.push({
      name: 'inverseBindMatrices present',
      ok: skins.length >= 1 && typeof skins[0].inverseBindMatrices === 'number'
    });

    var prims = 0, skinnedPrims = 0, doubleSidedLofts = 0, anisoWithoutTangent = 0;
    var gltfMats = gj.materials || [];
    var organicNonZeroMetallic = 0;
    gltfMats.forEach(function (gm) {
      var name = String(gm.name || '');
      if (name.indexOf('mat_cyber') === -1 && name.indexOf('mat_gizmo') === -1) {
        var mr = gm.pbrMetallicRoughness || {};
        var met = mr.metallicFactor === undefined ? 1.0 : mr.metallicFactor;
        if (met !== 0.0) organicNonZeroMetallic++;
      }
    });

    (gj.meshes || []).forEach(function (m) {
      var mName = String(m.name || '');
      (m.primitives || []).forEach(function (pr) {
        prims++;
        var attrs = pr.attributes || {};
        if (attrs.JOINTS_0 !== undefined && attrs.WEIGHTS_0 !== undefined) {
          skinnedPrims++;
        }
        var gm = typeof pr.material === 'number' ? gltfMats[pr.material] : null;
        if (gm && gm.doubleSided === true && mName.indexOf('Membrane') === -1 && mName.indexOf('wing') === -1) {
          doubleSidedLofts++;
        }
        if (gm && gm.extensions && gm.extensions.KHR_materials_anisotropy) {
          var hasNormalTex = !!(gm.normalTexture);
          var hasTangent = (attrs.TANGENT !== undefined);
          if (!hasTangent && !hasNormalTex) anisoWithoutTangent++;
        }
      });
    });

    checks.push({
      name: 'all avatar prims carry JOINTS_0+WEIGHTS_0',
      ok: skinnedPrims >= expectedSkinnedCount,
      detail: skinnedPrims + '/' + prims + ' prims skinned'
    });
    checks.push({
      name: 'closed lofts export front-sided (doubleSided == false)',
      ok: doubleSidedLofts === 0,
      detail: doubleSidedLofts + ' unexpected double-sided primitives'
    });
    checks.push({
      name: 'organic PBR materials export metallicFactor == 0.0',
      ok: organicNonZeroMetallic === 0,
      detail: organicNonZeroMetallic + ' non-zero organic metallic materials'
    });
    checks.push({
      name: 'anisotropic materials carry TANGENT or normalTexture',
      ok: anisoWithoutTangent === 0
    });

    var extUsed = gj.extensionsUsed || [];
    checks.push({
      name: 'glTF PBR extensions exported (sheen/clearcoat/anisotropy/ior)',
      ok: extUsed.indexOf('KHR_materials_clearcoat') !== -1 &&
          extUsed.indexOf('KHR_materials_anisotropy') !== -1 &&
          extUsed.indexOf('KHR_materials_ior') !== -1,
      detail: extUsed.join(', ')
    });

    return {
      gltf: gj,
      binOffset: binOffset,
      checks: checks,
      extensionsUsed: extUsed,
      skinnedPrims: skinnedPrims,
      totalPrims: prims
    };
  }

  var api = {
    STARTER_AVATAR_SLOTS: STARTER_AVATAR_SLOTS,
    MATERIALS_MANIFEST: MATERIALS_MANIFEST,
    FUR_BUDGETS: FUR_BUDGETS,
    srgbChannelToLinear: srgbChannelToLinear,
    linearChannelToSrgb: linearChannelToSrgb,
    parseSrgbHex: parseSrgbHex,
    srgbHexToLinearRGB: srgbHexToLinearRGB,
    srgbColorToLinearColor3: srgbColorToLinearColor3,
    srgbHexToLinearColor3: srgbHexToLinearColor3,
    deriveScarHex: deriveScarHex,
    deriveSheenLinearRGB: deriveSheenLinearRGB,
    detectFurPlatformTier: detectFurPlatformTier,
    createProceduralStudioEnvironment: createProceduralStudioEnvironment,
    configureStudioLightingAndPost: configureStudioLightingAndPost,
    getShortFurPeltTextures: getShortFurPeltTextures,
    getNoseLeatherTextures: getNoseLeatherTextures,
    getIrisTexture: getIrisTexture,
    getFurShellCutoutTextures: getFurShellCutoutTextures,
    createAvatarMaterials: createAvatarMaterials,
    syncAvatarMaterials: syncAvatarMaterials,
    ensureMeshTangents: ensureMeshTangents,
    buildCalibratedLoftGeometry: buildCalibratedLoftGeometry,
    createStudioLoftMesh: createStudioLoftMesh,
    linearizeLoftVertexColors: linearizeLoftVertexColors,
    buildCompositeEyePair: buildCompositeEyePair,
    mergeSkinnedMeshes: mergeSkinnedMeshes,
    buildExtrudedSkinnedShellMesh: buildExtrudedSkinnedShellMesh,
    buildBudgetedFurSystem: buildBudgetedFurSystem,
    validateExportedGlbBuffer: validateExportedGlbBuffer
  };

  global.AFStudioPBR = api;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : (typeof window !== 'undefined' ? window : this));
