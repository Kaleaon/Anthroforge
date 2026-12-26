/*
 * ShellFur — budgeted, bone-skinned shell-stack fur for Babylon.js 7.x (AnthroForge A10).
 *
 * Upgraded for AnthroForge Studio unified PBR & fur budgets (library/fur/budgets.json):
 *   - Supports 4-bone linear blend skinning (#include<bonesDeclaration> / #include<bonesVertex>)
 *     so shells deform live across all 36 avatar joints without freezeWorldMatrix().
 *   - Enforces platform caps from budgets.json:
 *       * Desktop (desktop_glb): max 8 shell layers (default 6), fuzz off by default,
 *         optional merged single-draw-call mode to stay <= 3 fur draw calls.
 *       * Mobile (webgl_mobile): shells disabled (0 shell clones) so fur stays at 1 draw call.
 *   - Conforms to A12 (FUR_SHADING.md): additive rim accent defaults to 0.0 (off unless requested).
 */
(function (global) {
  'use strict';

  const NOISE_SIZE = 256;
  const DESKTOP_SHELL_LAYERS_MAX = 8;

  function ensureShadersRegistered(BABYLON) {
    if (!BABYLON || !BABYLON.Effect || !BABYLON.Effect.ShadersStore) return;
    if (BABYLON.Effect.ShadersStore['shellfurVertexShader']) return;

    BABYLON.Effect.ShadersStore['shellfurVertexShader'] = /* glsl */`
      precision highp float;
      attribute vec3 position;
      attribute vec3 normal;
      #ifdef PATTERN_UV
      attribute vec2 uv;
      #endif
      #include<bonesDeclaration>
      #include<morphTargetsVertexGlobalDeclaration>
      #include<morphTargetsVertexDeclaration>[0..maxSimultaneousMorphTargets]

      uniform mat4 world;
      uniform mat4 viewProjection;
      uniform mat4 worldViewProjection;
      uniform float uShellT;
      uniform float uFurLength;
      uniform vec3 uBendDir;

      varying vec3 vBasePos;
      varying vec3 vNormalW;
      varying vec3 vWorldPos;
      varying float vT;
      #ifdef PATTERN_UV
      varying vec2 vUv;
      #endif

      void main(void) {
        vec3 positionUpdated = position;
        vec3 normalUpdated = normal;
        #include<morphTargetsVertexGlobal>
        #include<morphTargetsVertex>[0..maxSimultaneousMorphTargets]

        float t = uShellT;
        positionUpdated = positionUpdated + normalUpdated * (t * uFurLength) + uBendDir * (t * t * uFurLength);

        mat4 finalWorld = world;
        #include<bonesVertex>

        vBasePos = position;
        vT = t;
        #ifdef PATTERN_UV
        vUv = uv;
        #endif

        vec4 wp = finalWorld * vec4(positionUpdated, 1.0);
        vWorldPos = wp.xyz;
        vNormalW = normalize(mat3(finalWorld) * normalUpdated);
        #if NUM_BONE_INFLUENCERS > 0
          gl_Position = viewProjection * wp;
        #else
          gl_Position = worldViewProjection * vec4(positionUpdated, 1.0);
        #endif
      }`;

    BABYLON.Effect.ShadersStore['shellfurFragmentShader'] = /* glsl */`
      precision highp float;
      uniform sampler2D uNoise;
      uniform float uDensity;
      uniform float uPatternScale;
      uniform float uFuzz;
      uniform float uRim;
      uniform vec3 uRootColor;
      uniform vec3 uTipColor;
      uniform vec3 uLightDirW;
      uniform vec3 uCamPos;

      varying vec3 vBasePos;
      varying vec3 vNormalW;
      varying vec3 vWorldPos;
      varying float vT;
      #ifdef PATTERN_UV
      varying vec2 vUv;
      #endif

      void main(void) {
        #ifdef PATTERN_UV
          vec2 pat = vUv * uPatternScale;
        #else
          vec3 an = abs(vNormalW);
          vec2 proj = (an.x > an.y && an.x > an.z) ? vBasePos.zy
                    : (an.y > an.z) ? vBasePos.xz : vBasePos.xy;
          vec2 pat = proj * uPatternScale;
        #endif
        vec2 cell = floor(pat);
        vec4 nz = texture2D(uNoise, (cell + vec2(0.5)) / ${NOISE_SIZE}.0);
        float t = vT;
        if (nz.r > uDensity) discard;
        if (t > 0.35 + 0.65 * nz.b) discard;

        vec3 N = normalize(vNormalW);
        vec3 V = normalize(uCamPos - vWorldPos);
        float ndv = abs(dot(N, V));
        if (uFuzz > 0.0) {
          float fres = pow(1.0 - ndv, 2.0);
          if (nz.g > fres * uFuzz * 1.7) discard;
        }

        float diff = max(dot(N, uLightDirW), 0.0);
        vec3 col = mix(uRootColor, uTipColor, t);
        col *= 0.30 + 0.70 * diff;
        col *= 0.55 + 0.45 * t;
        col *= 0.85 + 0.30 * nz.g;
        if (uRim > 0.0) {
          col += uTipColor * pow(1.0 - ndv, 3.5) * min(0.25, uRim);
        }
        gl_FragColor = vec4(col, 1.0);
      }`;
  }

  /** Shared tiling RGBA noise texture (per-strand randomness source). */
  function getNoiseTexture(scene) {
    const B = global.BABYLON || (typeof BABYLON !== 'undefined' ? BABYLON : null);
    ensureShadersRegistered(B);
    const key = '__shellfurNoise';
    if (scene[key]) return scene[key];
    const data = new Uint8Array(NOISE_SIZE * NOISE_SIZE * 4);
    let s = 0x2f6e2b1;
    for (let i = 0; i < data.length; i++) {
      s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
      data[i] = (s >>> 16) & 0xff;
    }
    const tex = new B.RawTexture(
      data, NOISE_SIZE, NOISE_SIZE,
      B.Engine.TEXTUREFORMAT_RGBA, scene,
      false,
      false, B.Texture.NEAREST_SAMPLINGMODE);
    tex.wrapU = tex.wrapV = B.Texture.WRAP_ADDRESSMODE;
    scene[key] = tex;
    return tex;
  }

  function isMobileTier(options) {
    const opts = options || {};
    const forced = opts.forcePlatform || opts.platform || null;
    if (forced) {
      return forced === 'webgl_mobile' || forced === 'mobile' || forced === 'low';
    }
    if (typeof opts.mobile === 'boolean') return opts.mobile;
    if (typeof opts.isMobile === 'boolean') return opts.isMobile;
    if (typeof global !== 'undefined' && global.location && global.location.search) {
      try {
        const params = new URLSearchParams(global.location.search);
        const q = params.get('furTier') || params.get('platform');
        if (q === 'mobile' || q === 'webgl_mobile' || q === 'low') return true;
        if (q === 'desktop' || q === 'desktop_glb') return false;
      } catch (_e) { /* ignore */ }
    }
    if (typeof global !== 'undefined') {
      const tgMobile = !!(global.Telegram && global.Telegram.WebApp &&
        /android|ios/i.test(String(global.Telegram.WebApp.platform || '')));
      if (tgMobile) return true;
      if (global.innerWidth) {
        const narrow = global.innerWidth <= 900;
        let coarse = false;
        try {
          coarse = !!(global.matchMedia && global.matchMedia('(pointer: coarse)').matches && global.innerWidth <= 1024);
        } catch (_e2) { /* ignore */ }
        if (narrow || coarse) return true;
      }
    }
    return false;
  }

  function getDefaults(B) {
    return {
      shells: 6,                    // Budgeted <= 8 layers on desktop (0 on mobile)
      furLength: 0.032,
      density: 0.65,
      patternScale: 200,
      bend: 0.3,
      bendDir: B ? new B.Vector3(0, -1, 0) : { x: 0, y: -1, z: 0 },
      fuzz: 0.0,                    // Off by default to honour draw-call cap
      rim: 0.0,                     // Off by default per FUR_SHADING.md §5
      rootColor: B ? new B.Color3(0.13, 0.08, 0.045) : { r: 0.13, g: 0.08, b: 0.045 },
      tipColor: B ? new B.Color3(0.55, 0.38, 0.22) : { r: 0.55, g: 0.38, b: 0.22 },
      lightDir: B ? new B.Vector3(0.4, 0.8, 0.45).normalize() : { x: 0.4, y: 0.8, z: 0.45 }
    };
  }

  function getSceneRuntime(scene) {
    const key = '__shellfurRuntime';
    if (!scene[key]) {
      scene[key] = {
        basePool: new Map(),
        shaderPool: new Map(),
        observer: null
      };
    }
    return scene[key];
  }

  function ensureSceneObserver(scene, runtime) {
    if (runtime.shaderPool.size === 0) {
      if (runtime.observer) {
        scene.onBeforeRenderObservable.remove(runtime.observer);
        runtime.observer = null;
      }
      return;
    }
    if (runtime.observer) return;
    runtime.observer = scene.onBeforeRenderObservable.add(() => {
      const cam = scene.activeCamera;
      const preparedSkeletons = new Set();
      const skeletonMatrices = new Map();
      for (const entry of runtime.shaderPool.values()) {
        if (entry.refCount <= 0) continue;
        const mt = entry.material;
        if (cam) mt.setVector3('uCamPos', cam.globalPosition);
        const skel = entry.skeleton;
        if (skel) {
          if (!preparedSkeletons.has(skel)) {
            skel.prepare();
            preparedSkeletons.add(skel);
          }
          if (skel.isUsingTextureForMatrices && skel._transformMatrixTexture) {
            mt.setTexture('boneSampler', skel._transformMatrixTexture);
            mt.setFloat('boneTextureWidth', skel._transformMatrixTexture.getSize().width);
          } else {
            let mats = skeletonMatrices.get(skel);
            if (!mats) {
              let liveSource = null;
              for (const s of entry.sources) {
                if (s && !s.isDisposed()) { liveSource = s; break; }
              }
              mats = skel.getTransformMatrices(liveSource);
              skeletonMatrices.set(skel, mats);
            }
            if (mats) {
              mt.setFloats('mBones', mats);
            }
          }
        }
      }
    });
  }

  function fmtColor3(c) {
    return `${c.r.toFixed(3)},${c.g.toFixed(3)},${c.b.toFixed(3)}`;
  }

  function fmtVec3(v) {
    return `${v.x.toFixed(3)},${v.y.toFixed(3)},${v.z.toFixed(3)}`;
  }

  function paramValuesEqual(a, b) {
    if (a === b) return true;
    if (typeof a === 'number' && typeof b === 'number') return Math.abs(a - b) < 1e-6;
    if (a && b && typeof a === 'object' && typeof b === 'object') {
      if ('r' in a && 'r' in b) {
        return Math.abs(a.r - b.r) < 1e-5 && Math.abs(a.g - b.g) < 1e-5 && Math.abs(a.b - b.b) < 1e-5;
      }
      if ('x' in a && 'x' in b) {
        return Math.abs(a.x - b.x) < 1e-5 && Math.abs(a.y - b.y) < 1e-5 && Math.abs(a.z - b.z) < 1e-5;
      }
    }
    return false;
  }

  function isMaterialAlive(scene, mat) {
    if (!mat) return false;
    if (typeof mat.isDisposed === 'function' && mat.isDisposed()) return false;
    if (scene.materials && scene.materials.indexOf(mat) === -1) return false;
    return true;
  }

  function acquireBaseMaterial(B, scene, runtime, origMaterial, rootColor) {
    if (!origMaterial ||
        !(origMaterial instanceof B.StandardMaterial ||
          origMaterial instanceof B.PBRMaterial)) {
      return null;
    }
    const matId = origMaterial.uniqueId !== undefined ? origMaterial.uniqueId : origMaterial.name;
    const kind = origMaterial instanceof B.PBRMaterial ? 'pbr' : 'std';
    const key = `${kind}|${matId}|${fmtColor3(rootColor)}`;
    let entry = runtime.basePool.get(key);
    if (entry && !isMaterialAlive(scene, entry.material)) {
      runtime.basePool.delete(key);
      entry = null;
    }
    if (!entry) {
      const cloned = origMaterial.clone((origMaterial.name || 'coat') + '_furbase');
      const dk = rootColor.scale(1.6);
      if (cloned instanceof B.PBRMaterial) {
        cloned.metallic = 0.0;
        cloned.albedoColor = cloned.albedoColor.scale(0.45).add(dk.scale(0.4));
      } else {
        cloned.diffuseColor = cloned.diffuseColor.scale(0.45).add(dk.scale(0.4));
      }
      entry = { key, material: cloned, refCount: 0 };
      runtime.basePool.set(key, entry);
    }
    entry.refCount++;
    return entry;
  }

  function releaseBaseMaterial(runtime, entry) {
    if (!entry) return;
    entry.refCount--;
    if (entry.refCount <= 0) {
      runtime.basePool.delete(entry.key);
      try { entry.material.dispose(); } catch (e) {}
    }
  }

  /**
   * Attach budgeted bone-skinned shell fur to a mesh.
   * Respects library/fur/budgets.json:
   * - Mobile: 0 shells (1 draw call on source coat mesh).
   * - Desktop: clamps shells <= 8 and binds source.skeleton without freezeWorldMatrix().
   */
  function attach(scene, source, options) {
    const B = global.BABYLON || (typeof BABYLON !== 'undefined' ? BABYLON : null);
    ensureShadersRegistered(B);
    const params = Object.assign({}, getDefaults(B), options || {});
    const mobile = isMobileTier(options);
    params.shells = mobile ? 0 : Math.max(0, Math.min(DESKTOP_SHELL_LAYERS_MAX, Math.round(params.shells)));

    const runtime = getSceneRuntime(scene);
    const noise = getNoiseTexture(scene);
    const hasUV = source.isVerticesDataPresent(B.VertexBuffer.UVKind);
    const hasSkin = !!(source.skeleton &&
      source.isVerticesDataPresent(B.VertexBuffer.MatricesIndicesKind) &&
      source.isVerticesDataPresent(B.VertexBuffer.MatricesWeightsKind));
    const numInfluencers = hasSkin ? (source.numBoneInfluencers || 4) : 0;
    const boneTexWidth = (hasSkin && source.skeleton.isUsingTextureForMatrices && source.skeleton._transformMatrixTexture)
      ? source.skeleton._transformMatrixTexture.getSize().width : 0;
    const patternSpace = hasUV ? 'uv' : 'object';
    const skeleton = hasSkin ? source.skeleton : null;
    const skeletonId = skeleton ? (skeleton.uniqueId !== undefined ? skeleton.uniqueId : (skeleton.id || skeleton.name || 'skel')) : 'none';
    const bonesPerMesh = skeleton ? (skeleton.bones.length + 1) : 0;
    const useBoneTex = !!(skeleton && skeleton.isUsingTextureForMatrices);

    const origMaterial = source.material;
    let baseEntry = acquireBaseMaterial(B, scene, runtime, origMaterial, params.rootColor);
    if (baseEntry) {
      source.material = baseEntry.material;
    }

    const group = { meshes: [], materials: [], entries: [], layers: [] };
    let disposed = false;

    function applyUniforms(mat, fuzzFlag) {
      mat.setFloat('uFurLength', params.furLength * (fuzzFlag ? 1.3 : 1.0));
      mat.setFloat('uDensity', params.density);
      mat.setFloat('uPatternScale', params.patternScale);
      mat.setFloat('uFuzz', fuzzFlag ? params.fuzz : 0.0);
      mat.setFloat('uRim', params.rim || 0.0);
      mat.setColor3('uRootColor', params.rootColor);
      mat.setColor3('uTipColor', params.tipColor);
      mat.setVector3('uBendDir', params.bendDir.scale(params.bend * 0.6));
      mat.setVector3('uLightDirW', params.lightDir);
    }

    function shaderPoolKey(t, isFuzz) {
      const fuzzFlag = isFuzz ? 1 : 0;
      const effLen = params.furLength * (fuzzFlag ? 1.3 : 1.0);
      const effFuzz = fuzzFlag ? params.fuzz : 0.0;
      return [
        hasUV ? 1 : 0,
        hasSkin ? 1 : 0,
        numInfluencers,
        bonesPerMesh,
        useBoneTex ? 1 : 0,
        skeletonId,
        t.toFixed(4),
        fuzzFlag,
        effLen.toFixed(4),
        params.density.toFixed(4),
        params.patternScale.toFixed(2),
        effFuzz.toFixed(4),
        (params.rim || 0).toFixed(4),
        fmtColor3(params.rootColor),
        fmtColor3(params.tipColor),
        params.bend.toFixed(3),
        fmtVec3(params.bendDir),
        fmtVec3(params.lightDir)
      ].join('|');
    }

    function acquireShellMaterial(t, isFuzz) {
      const key = shaderPoolKey(t, isFuzz);
      let entry = runtime.shaderPool.get(key);
      if (entry && !isMaterialAlive(scene, entry.material)) {
        runtime.shaderPool.delete(key);
        entry = null;
      }
      if (!entry) {
        const attrs = ['position', 'normal'];
        if (hasUV) attrs.push('uv');
        if (hasSkin) attrs.push('matricesIndices', 'matricesWeights');

        const defines = [];
        if (hasUV) defines.push('#define PATTERN_UV');
        if (hasSkin) {
          defines.push('#define NUM_BONE_INFLUENCERS ' + numInfluencers);
          defines.push('#define BonesPerMesh ' + bonesPerMesh);
          if (useBoneTex) {
            defines.push('#define BONETEXTURE');
          }
        }

        const mat = new B.ShaderMaterial(
          'shellfur_shared_' + (isFuzz ? 'fuzz' : t.toFixed(3)), scene,
          { vertex: 'shellfur', fragment: 'shellfur' },
          {
            attributes: attrs,
            uniforms: ['world', 'viewProjection', 'worldViewProjection', 'mBones', 'boneTextureWidth',
                       'uShellT', 'uFurLength', 'uBendDir', 'uDensity', 'uPatternScale',
                       'uFuzz', 'uRim', 'uRootColor', 'uTipColor', 'uLightDirW', 'uCamPos'],
            samplers: ['uNoise', 'boneSampler'],
            defines: defines
          });
        mat.setTexture('uNoise', noise);
        mat.setFloat('uShellT', t);
        mat.backFaceCulling = true;
        if (hasSkin && boneTexWidth > 0) {
          mat.setFloat('boneTextureWidth', boneTexWidth);
        }
        applyUniforms(mat, isFuzz ? 1 : 0);
        entry = {
          key,
          material: mat,
          refCount: 0,
          skeleton,
          sources: new Set()
        };
        runtime.shaderPool.set(key, entry);
      }
      entry.refCount++;
      entry.sources.add(source);
      ensureSceneObserver(scene, runtime);
      return entry;
    }

    function releaseShellMaterial(entry) {
      if (!entry) return;
      entry.refCount--;
      entry.sources.delete(source);
      if (entry.refCount <= 0) {
        runtime.shaderPool.delete(entry.key);
        try { entry.material.dispose(); } catch (e) {}
        ensureSceneObserver(scene, runtime);
      }
    }

    function syncPooledShaderMaterials() {
      for (let i = 0; i < group.entries.length; i++) {
        const layer = group.layers[i];
        const oldEntry = group.entries[i];
        const newKey = shaderPoolKey(layer.t, layer.isFuzz);
        if (oldEntry && oldEntry.key === newKey) continue;

        if (oldEntry && oldEntry.refCount === 1 && !runtime.shaderPool.has(newKey)) {
          runtime.shaderPool.delete(oldEntry.key);
          oldEntry.key = newKey;
          runtime.shaderPool.set(newKey, oldEntry);
          applyUniforms(oldEntry.material, layer.isFuzz ? 1 : 0);
          continue;
        }

        const newEntry = acquireShellMaterial(layer.t, layer.isFuzz);
        group.entries[i] = newEntry;
        group.materials[i] = newEntry.material;
        if (group.meshes[i] && !group.meshes[i].isDisposed()) {
          group.meshes[i].material = newEntry.material;
        }
        releaseShellMaterial(oldEntry);
      }
    }

    function buildShells() {
      for (const m of group.meshes) {
        m.morphTargetManager = null;
        m.dispose(false, false);
      }
      for (const entry of group.entries) releaseShellMaterial(entry);
      group.meshes.length = 0;
      group.materials.length = 0;
      group.entries.length = 0;
      group.layers.length = 0;

      if (params.shells <= 0) return;

      const bb = source.getBoundingInfo().boundingBox;
      const grow = params.furLength * 2.5 + 0.12;
      const bmin = bb.minimum.subtract(new B.Vector3(grow, grow, grow));
      const bmax = bb.maximum.add(new B.Vector3(grow, grow, grow));

      function addShell(t, isFuzz) {
        const shell = source.clone(source.name + (isFuzz ? '_fuzz' : '_shell' + Math.round(t * 1000)));
        shell.parent = source.parent;
        shell.position.copyFrom(source.position);
        shell.rotation.copyFrom(source.rotation);
        if (source.rotationQuaternion) shell.rotationQuaternion = source.rotationQuaternion.clone();
        shell.scaling.copyFrom(source.scaling);
        if (hasSkin) {
          shell.skeleton = source.skeleton;
          shell.numBoneInfluencers = numInfluencers;
        }
        if (source.morphTargetManager) {
          shell.morphTargetManager = source.morphTargetManager;
        }
        const entry = acquireShellMaterial(t, isFuzz);
        shell.material = entry.material;
        shell.isPickable = false;
        shell.receiveShadows = false;
        shell.metadata = { isShellFurClone: true, furSource: source.name };
        shell.setBoundingInfo(new B.BoundingInfo(bmin, bmax));
        // IMPORTANT: Do NOT call shell.freezeWorldMatrix() — shells must follow skeletal poses & transforms live!
        group.meshes.push(shell);
        group.materials.push(entry.material);
        group.entries.push(entry);
        group.layers.push({ t, isFuzz });
      }

      const clampedShells = Math.min(DESKTOP_SHELL_LAYERS_MAX, params.shells);
      for (let i = 1; i <= clampedShells; i++) addShell(i / clampedShells, false);
      if (!mobile && params.fuzz > 0 && clampedShells < DESKTOP_SHELL_LAYERS_MAX) {
        addShell(1.0, true);
      }
    }

    buildShells();

    return {
      params,
      patternSpace,
      isSkinned: hasSkin,
      get meshes() { return group.meshes; },
      get drawCalls() { return 1 + group.meshes.length; },
      setParam(name, value) {
        if (disposed) return;
        if (paramValuesEqual(params[name], value)) return;
        params[name] = value;
        if (name === 'fuzz' || name === 'shells') {
          params.shells = mobile ? 0 : Math.max(0, Math.min(DESKTOP_SHELL_LAYERS_MAX, Math.round(params.shells)));
          buildShells();
          return;
        }
        if (name === 'rootColor' && baseEntry) {
          const nextBase = acquireBaseMaterial(B, scene, runtime, origMaterial, params.rootColor);
          if (nextBase && !source.isDisposed() && source.material === baseEntry.material) {
            source.material = nextBase.material;
          }
          releaseBaseMaterial(runtime, baseEntry);
          baseEntry = nextBase;
        }
        syncPooledShaderMaterials();
      },
      setShellCount(n) {
        if (disposed) return;
        const clamped = mobile ? 0 : Math.max(0, Math.min(DESKTOP_SHELL_LAYERS_MAX, Math.round(n)));
        if (params.shells === clamped) return;
        params.shells = clamped;
        buildShells();
      },
      dispose() {
        if (disposed) return;
        disposed = true;
        for (const m of group.meshes) {
          m.morphTargetManager = null;
          m.dispose(false, false);
        }
        for (const entry of group.entries) releaseShellMaterial(entry);
        group.meshes.length = 0;
        group.materials.length = 0;
        group.entries.length = 0;
        group.layers.length = 0;
        if (baseEntry) {
          if (!source.isDisposed() && source.material === baseEntry.material) {
            source.material = origMaterial;
          }
          releaseBaseMaterial(runtime, baseEntry);
          baseEntry = null;
        }
      }
    };
  }

  const BInit = global.BABYLON || (typeof BABYLON !== 'undefined' ? BABYLON : null);
  ensureShadersRegistered(BInit);
  const api = {
    attach,
    getNoiseTexture,
    get DEFAULTS() { return getDefaults(global.BABYLON || (typeof BABYLON !== 'undefined' ? BABYLON : null)); },
    DESKTOP_SHELL_LAYERS_MAX
  };
  global.ShellFur = api;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : (typeof window !== 'undefined' ? window : this));
