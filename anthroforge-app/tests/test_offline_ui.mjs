// Offline asset & no-BABYLON startup smoke tests for both HTML studios.
// Run with: node tests/test_offline_ui.mjs
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const require = createRequire(import.meta.url);
const APP_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const REPO_ROOT = path.resolve(APP_ROOT, '..');

const AFShareCode = require(path.join(APP_ROOT, 'telegram-miniapp', 'sharecode.js'));
const AFVocabulary = require(path.join(APP_ROOT, 'telegram-miniapp', 'vocabulary.js'));
const AFPresets = require(path.join(APP_ROOT, 'telegram-miniapp', 'presets.js'));
const AFRecord = require(path.join(APP_ROOT, 'telegram-miniapp', 'record.js'));
const AFSculpt = require(path.join(APP_ROOT, 'telegram-miniapp', 'sculpt.js'));
const AFPlanRigs = require(path.join(APP_ROOT, 'telegram-miniapp', 'plan_rigs.js'));
const AFPBRStudio = require(path.join(APP_ROOT, 'telegram-miniapp', 'pbr_studio.js'));
const AFAvatarPipeline = require(path.join(APP_ROOT, 'telegram-miniapp', 'avatar_pipeline.js'));

const V2_HTML_PATH = path.join(REPO_ROOT, 'anthroforge-v2', 'anthroforge_3d_pro_v2.html');
const MINI_HTML_PATH = path.join(APP_ROOT, 'telegram-miniapp', 'index.html');

function extractTagUrls(html) {
  const urls = [];
  for (const m of html.matchAll(/<script\b([^>]*)>/gi)) {
    const attrs = m[1];
    const srcMatch = attrs.match(/\bsrc=["']([^"']+)["']/i);
    if (srcMatch) {
      urls.push({ tag: 'script', url: srcMatch[1], defer: /\bdefer\b/i.test(attrs) });
    }
  }
  for (const m of html.matchAll(/<link\b([^>]*)>/gi)) {
    const attrs = m[1];
    const hrefMatch = attrs.match(/\bhref=["']([^"']+)["']/i);
    if (hrefMatch) {
      urls.push({ tag: 'link', url: hrefMatch[1], defer: false });
    }
  }
  return urls;
}

// 1. Static offline asset verification for Desktop v2 HTML
const v2Html = readFileSync(V2_HTML_PATH, 'utf8');
const v2Urls = extractTagUrls(v2Html);
const v2External = v2Urls.filter((u) => /^https?:\/\//i.test(u.url));
assert.deepEqual(v2External, [], `v2 HTML must have zero external script/link URLs, found: ${JSON.stringify(v2External)}`);
assert.ok(v2Html.includes('<style id="tailwind-built">'), 'v2 HTML must embed precompiled Tailwind CSS');
assert.ok(v2Urls.some((u) => u.url === 'lib/babylon.js' && u.defer), 'v2 HTML must load deferred vendored lib/babylon.js');
for (const lazyLocal of ['lib/babylonjs.loaders.min.js', 'lib/babylonjs.serializers.min.js']) {
  assert.ok(v2Html.includes(`'${lazyLocal}'`), `v2 HTML must reference local on-demand plugin ${lazyLocal}`);
  const resolved = path.resolve(path.dirname(V2_HTML_PATH), lazyLocal);
  assert.ok(existsSync(resolved), `v2 HTML local on-demand plugin missing on disk: ${lazyLocal} -> ${resolved}`);
}
for (const entry of v2Urls) {
  const resolved = path.resolve(path.dirname(V2_HTML_PATH), entry.url);
  assert.ok(existsSync(resolved), `v2 HTML local asset missing on disk: ${entry.url} -> ${resolved}`);
}
assert.match(v2Html, /id="status-text"[^>]*>Initializing 3D Viewport/, 'v2 HTML must start in loading state');

// 2. Static offline asset verification for Telegram Mini App HTML
const miniHtml = readFileSync(MINI_HTML_PATH, 'utf8');
const miniUrls = extractTagUrls(miniHtml);
const miniExternal = miniUrls.filter((u) => /^https?:\/\//i.test(u.url));
assert.equal(miniExternal.length, 1, `Mini App HTML must only reference telegram-web-app.js externally, found: ${JSON.stringify(miniExternal)}`);
assert.equal(miniExternal[0].url, 'https://telegram.org/js/telegram-web-app.js');
assert.equal(miniExternal[0].defer, true, 'telegram-web-app.js must have defer attribute');
assert.ok(miniUrls.some((u) => u.url === 'lib/babylon.js' && u.defer), 'Mini App HTML must load deferred vendored lib/babylon.js');
for (const lazyLocal of ['lib/babylonjs.loaders.min.js', 'lib/babylonjs.serializers.min.js', 'print_stl.js']) {
  assert.ok(!miniUrls.some((u) => u.url === lazyLocal), `Mini App HTML must not statically load ${lazyLocal} at startup`);
  assert.ok(miniHtml.includes(`'${lazyLocal}'`), `Mini App HTML must reference local on-demand script ${lazyLocal}`);
  const resolved = path.resolve(path.dirname(MINI_HTML_PATH), lazyLocal);
  assert.ok(existsSync(resolved), `Mini App HTML local on-demand script missing on disk: ${lazyLocal} -> ${resolved}`);
}
for (const entry of miniUrls.filter((u) => !/^https?:\/\//i.test(u.url))) {
  const resolved = path.resolve(path.dirname(MINI_HTML_PATH), entry.url);
  assert.ok(existsSync(resolved), `Mini App HTML local asset missing on disk: ${entry.url} -> ${resolved}`);
}
assert.match(miniHtml, /id="status-text"[^>]*>Initializing 3D Viewport/, 'Mini App HTML must start in loading state');

// 3. No-BABYLON runtime smoke harness for both studios
function runNoBabylonSmoke(htmlPath, html, { withDeferredTelegram = false } = {}) {
  const elements = new Map();
  const domListeners = [];
  const makeClassList = (initial = []) => {
    const set = new Set(initial);
    return {
      _set: set,
      add(...cls) { cls.forEach((c) => set.add(c)); },
      remove(...cls) { cls.forEach((c) => set.delete(c)); },
      toggle(c, force) {
        if (force === undefined) {
          if (set.has(c)) set.delete(c); else set.add(c);
        } else if (force) {
          set.add(c);
        } else {
          set.delete(c);
        }
      },
      contains(c) { return set.has(c); },
    };
  };
  const makeEl = (id = '') => ({
    id,
    value: '',
    textContent: '',
    innerHTML: '',
    checked: true,
    style: {},
    dataset: {},
    children: [],
    listeners: {},
    classList: makeClassList(id === 'btn-retry-3d' ? ['hidden'] : []),
    addEventListener(type, fn) {
      if (!this.listeners[type]) this.listeners[type] = [];
      this.listeners[type].push(fn);
    },
    appendChild(child) { this.children.push(child); return child; },
    setAttribute() {},
    getAttribute() { return ''; },
    querySelectorAll() { return []; },
    select() {},
    remove() {},
    click() {
      (this.listeners.click || []).forEach((fn) => fn({ currentTarget: this, target: this }));
    },
  });
  const getEl = (id) => {
    if (!elements.has(id)) elements.set(id, makeEl(id));
    return elements.get(id);
  };
  getEl('af-char-name').value = 'Offline Fox';

  const errors = [];
  const headScripts = [];
  const context = {
    AFShareCode, AFVocabulary, AFPresets, AFRecord, AFSculpt, AFPlanRigs, AFPBRStudio, AFAvatarPipeline,
    console: { log() {}, warn() {}, error: (...args) => errors.push(args.join(' ')) },
    Math, Date, Number, String, Boolean, Object, Array, Set, Map,
    Float32Array, Uint8Array, Uint16Array, Uint32Array, Int8Array, Int32Array, DataView, ArrayBuffer,
    TextEncoder, TextDecoder, Blob, Response, CompressionStream, DecompressionStream,
    URL: { createObjectURL: () => 'blob:mock', revokeObjectURL: () => {} },
    performance: { now: () => 0 },
    setTimeout: () => 1, clearTimeout: () => {}, setInterval: () => 1, clearInterval: () => {},
    navigator: {}, devicePixelRatio: 1,
    document: {
      getElementById: getEl,
      querySelectorAll: () => [],
      createElement: (tag) => makeEl(tag),
      addEventListener: (ev, fn) => { if (ev === 'DOMContentLoaded') domListeners.push(fn); },
      documentElement: { style: { setProperty() {} } },
      head: { appendChild(el) { headScripts.push(el); return el; } },
      body: { classList: makeClassList(), appendChild() {} },
      execCommand: () => true,
    },
  };
  context.window = context;
  context.globalThis = context;
  context.window.addEventListener = (ev, fn) => { if (ev === 'DOMContentLoaded') domListeners.push(fn); };

  const scriptBlocks = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1]);
  assert.ok(scriptBlocks.length >= 1, `expected inline script blocks in ${htmlPath}`);
  vm.createContext(context);
  vm.runInContext(readFileSync(path.join(APP_ROOT, 'telegram-miniapp', 'studio-engine.js'), 'utf8'), context);
  vm.runInContext(readFileSync(path.join(APP_ROOT, 'telegram-miniapp', 'record.js'), 'utf8'), context);
  for (const block of scriptBlocks) {
    vm.runInContext(block, context);
  }

  let tgMainButtonShown = false;
  if (withDeferredTelegram) {
    // Simulate deferred telegram-web-app.js executing right before DOMContentLoaded
    context.window.Telegram = {
      WebApp: {
        initData: '',
        themeParams: {},
        ready() {},
        expand() {},
        sendData() {},
        MainButton: {
          setText() {},
          show() { tgMainButtonShown = true; },
          onClick() {},
          showProgress() {},
          hideProgress() {},
        },
      },
    };
  }

  // Must not throw even though BABYLON is undefined
  for (const fn of domListeners) fn();

  const statusText = getEl('status-text').textContent;
  const statusDot = getEl('status-dot');
  const retryBtn = getEl('btn-retry-3d');
  assert.match(statusText, /3D Viewport Unavailable/i, `${htmlPath}: expected error status text, got ${statusText}`);
  assert.ok(!statusText.includes('32-Bone LBS Rig Ready'), `${htmlPath}: must not show false ready text`);
  assert.ok(statusDot.classList.contains('status-dot-error'), `${htmlPath}: status dot must use error class`);
  assert.ok(!retryBtn.classList.contains('hidden'), `${htmlPath}: retry button must be visible on 3D failure`);

  // Non-3D UI controls were populated before initBabylon() failed
  assert.ok(getEl('sel-bone').children.length > 0, `${htmlPath}: bone selector must be populated`);
  assert.ok(getEl('parts-grid').children.length > 0, `${htmlPath}: parts grid must be populated`);
  assert.ok(getEl('socket-dropzones').children.length > 0, `${htmlPath}: socket dropzones must be populated`);

  // Interactive controls (sliders, species preset, .afchar.json export, GLB export toast) work without throwing
  const samsonEl = getEl('rng-bsd-samson');
  samsonEl.value = '45';
  (samsonEl.listeners.input || []).forEach((fn) => fn({ target: samsonEl }));
  assert.equal(context.__AF.state.bodyslide.samson, 45);

  // Clicking Export .GLB must not throw and must show a clear toast
  getEl('btn-export-glb').click();
  assert.match(getEl('toast-message').textContent || getEl('toast-box').textContent, /3D viewport is unavailable/i);

  // Canonical .afchar.json record builder works offline without WebGL
  const rec = context.window.AFBuildRecord();
  assert.equal(rec.format, 'anthroforge.character');
  assert.equal(rec.sliders['body.build.muscle'], 0.45);
  if (withDeferredTelegram) {
    assert.equal(tgMainButtonShown, true, 'deferred Telegram.WebApp must still activate MainButton');
    assert.equal(rec.identity.source, 'telegram-miniapp');
  }
  return { context, headScripts };
}

runNoBabylonSmoke(V2_HTML_PATH, v2Html);
const miniSmoke = runNoBabylonSmoke(MINI_HTML_PATH, miniHtml, { withDeferredTelegram: true });

// 4. Verify Mini App on-demand plugin loader deduplication and retry-after-failure
{
  const { context, headScripts } = miniSmoke;
  assert.equal(typeof context.window.ensureBabylonPlugin, 'function', 'Mini App must expose ensureBabylonPlugin');

  // Concurrent calls share the same in-flight promise and inject only one <script>
  const p1 = context.window.ensureBabylonPlugin('print_stl');
  const p2 = context.window.ensureBabylonPlugin('print_stl');
  assert.strictEqual(p1, p2, 'concurrent ensureBabylonPlugin calls must return the shared in-flight promise');
  assert.equal(headScripts.length, 1, 'concurrent calls must inject only one script element');
  assert.equal(headScripts[0].src, 'print_stl.js');

  // Simulate load failure: both callers reject and failed cache entry is cleared
  headScripts[0].onerror();
  await assert.rejects(p1, /Failed to load print_stl\.js/);
  await assert.rejects(p2, /Failed to load print_stl\.js/);

  // Retry after failure injects a fresh <script> and resolves once AFPrintSTL registers
  const pRetry = context.window.ensureBabylonPlugin('print_stl');
  assert.equal(headScripts.length, 2, 'retry after failure must inject a new script element');
  assert.equal(headScripts[1].src, 'print_stl.js');
  context.AFPrintSTL = { buildAvatarSTL: async () => ({}) };
  headScripts[1].onload();
  await pRetry;
}

console.log('test_offline_ui: all checks passed');
