// Automated regression tests for editor copy hardening, 36-bone consistency,
// accessible controls (sliders, part cards, sockets, tablists, selectable text),
// and shared import modal behavior across desktop & Telegram Mini App editors.
//
// Run: node anthroforge-app/tests/test_editor_accessibility.mjs

import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '..', '..');

const EDITORS = [
  {
    name: 'desktop',
    path: path.join(REPO_ROOT, 'anthroforge-v2', 'anthroforge_3d_pro_v2.html'),
  },
  {
    name: 'miniapp',
    path: path.join(REPO_ROOT, 'anthroforge-app', 'telegram-miniapp', 'index.html'),
  },
];

const FORBIDDEN_VISIBLE_TERMS = [
  /\bLBS\b/,
  /Linear Blend Skinning/i,
  /\bBodySlide\b/i,
  /\bOSD\b/,
  /\bSAM\b/,
  /\bSamson\b/,
  /\bSamuel\b/,
  /\bSamael\b/,
  /\bSoS\b/,
  /\bSOS\b/,
  /\bXPMSE\b/,
  /\bBento\b/,
  /\bRaceMenu\b/,
  /\bRuthAndRoth\b/,
  /\bBBW\b/,
  /\bShouldersFix\b/,
  /\bMeaner\b/,
  /MatricesWeightsKind/,
  /MatricesWeights/,
  /MatricesIndices/,
  /\bGenBase\b/,
  /\bGenScrot\b/,
  /\bGen0[1-4]\b/,
  /\bRotX\b/,
  /\bLaplacian\b/,
  /\bSubD\b/,
  /\bPBR\b/,
  /Fresnel Rim/i,
  /Zap\/Addon/i,
  /true_furry_rig_version\.glb/i,
  /\bfurry\.glb\b/i,
  /Models\/perfect-bara-rigged/i,
  /32-Bone/i,
  /32-Joint/i,
  /32 bones/i,
];

function stripScriptsStylesComments(html) {
  return html
    .replace(/<script[\s\S]*?<\/script>/gi, ' ')
    .replace(/<style[\s\S]*?<\/style>/gi, ' ')
    .replace(/<!--[\s\S]*?-->/g, ' ');
}

function extractVisibleTextAndTitles(html) {
  const markup = stripScriptsStylesComments(html);
  const titles = [...markup.matchAll(/\btitle="([^"]*)"/g)].map(m => m[1]);
  const textOnly = markup.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
  return { textOnly, titles };
}

// ---------------------------------------------------------------------------
// 1. Static HTML & JS hardening checks on both editors
// ---------------------------------------------------------------------------
for (const editor of EDITORS) {
  const html = fs.readFileSync(editor.path, 'utf8');
  const { textOnly, titles } = extractVisibleTextAndTitles(html);

  // 1a. Zero forbidden modding acronyms / engine jargon / 32-bone strings in visible markup & tooltips
  for (const re of FORBIDDEN_VISIBLE_TERMS) {
    assert.equal(
      re.test(textOnly),
      false,
      `${editor.name}: visible HTML text still contains forbidden term ${re}`,
    );
    for (const t of titles) {
      assert.equal(
        re.test(t),
        false,
        `${editor.name}: title attribute "${t}" still contains forbidden term ${re}`,
      );
    }
  }

  // 1b. Check user-facing JS catalog / profile / socket / toast strings in shared studio-engine.js
  // (checked once below against studio-engine.js so both editors share the same verified engine)

  // 1c. No global user-select: none in * rule
  const starRuleMatch = html.match(/\*\s*\{([^}]*)\}/);
  assert.ok(starRuleMatch, `${editor.name}: expected * CSS rule`);
  assert.equal(
    /user-select\s*:\s*none/i.test(starRuleMatch[1]),
    false,
    `${editor.name}: * rule must not contain global user-select: none`,
  );

  // 1d. All 36 HTML <input type="range"> sliders have a matching <label for=...> and aria-valuetext
  const rangeTags = [...html.matchAll(/<input\b[^>]*type="range"[^>]*>/gi)].map(m => m[0]);
  assert.equal(rangeTags.length, 36, `${editor.name}: expected 36 HTML range sliders, got ${rangeTags.length}`);
  for (const tag of rangeTags) {
    const idMatch = tag.match(/\bid="([^"]+)"/);
    assert.ok(idMatch, `${editor.name}: range input missing id: ${tag}`);
    const id = idMatch[1];
    assert.ok(
      new RegExp(`<label\\b[^>]*\\bfor="${id}"`, 'i').test(html),
      `${editor.name}: range slider #${id} missing <label for="${id}">`,
    );
    assert.ok(
      /\baria-valuetext="[^"]+"/i.test(tag),
      `${editor.name}: range slider #${id} missing initial aria-valuetext`,
    );
  }

  // 1e. Required ARIA tablists & tabpanels
  for (const tablistId of ['base-body-tabs', 'category-tabs', 'anim-tabs', 'inspector-tabs']) {
    assert.ok(
      new RegExp(`id="${tablistId}"[^>]*role="tablist"|role="tablist"[^>]*id="${tablistId}"`, 'i').test(html),
      `${editor.name}: #${tablistId} must have role="tablist"`,
    );
  }
  for (const panelId of ['rtab-content-rig', 'rtab-content-morphs', 'rtab-content-materials']) {
    assert.ok(
      new RegExp(`id="${panelId}"[^>]*role="tabpanel"`, 'i').test(html),
      `${editor.name}: #${panelId} must have role="tabpanel"`,
    );
  }

  // 1f. Accessible import modal attributes
  assert.ok(
    /id="af-import-modal"[^>]*role="dialog"[^>]*aria-modal="true"[^>]*aria-labelledby="af-import-title"/i.test(html),
    `${editor.name}: #af-import-modal missing dialog ARIA attributes`,
  );
  assert.ok(
    /id="af-import-title"/i.test(html),
    `${editor.name}: #af-import-title heading missing`,
  );
  assert.ok(
    /id="af-import-status"[^>]*role="status"[^>]*aria-live="polite"/i.test(html),
    `${editor.name}: #af-import-status missing polite live region attributes`,
  );

  // 1g. Color hex readouts must not be wrapped inside <label> and must carry selectable-text
  for (const colKey of ['primary', 'secondary', 'accent', 'glow', 'claws']) {
    assert.ok(
      new RegExp(`<label\\b[^>]*for="col-${colKey}"`, 'i').test(html),
      `${editor.name}: #col-${colKey} missing explicit <label for="col-${colKey}">`,
    );
    assert.ok(
      new RegExp(`id="hex-${colKey}"[^>]*selectable-text`, 'i').test(html),
      `${editor.name}: #hex-${colKey} missing selectable-text class`,
    );
  }

  // 1h. Status text, poly counter, bone weight stats, weight bone name carry selectable-text
  for (const selId of ['status-text', 'poly-counter', 'lbl-weight-bone', 'lbl-bone-weight-stats']) {
    assert.ok(
      new RegExp(`id="${selId}"[^>]*selectable-text`, 'i').test(html),
      `${editor.name}: #${selId} missing selectable-text class`,
    );
  }

  // 1i. No tiny text-[9px] or text-[10px] remaining in visible markup
  const markupOnly = stripScriptsStylesComments(html);
  assert.equal(
    /text-\[9px\]|text-\[10px\]/.test(markupOnly),
    false,
    `${editor.name}: visible markup still contains text-[9px] or text-[10px]`,
  );

  // 1j-1k. Part cards, sockets, and pose reset toast are verified in shared studio-engine.js below.
}

// ---------------------------------------------------------------------------
// 1b/1j/1k. Shared studio-engine.js catalog, button, and 36-bone checks
// ---------------------------------------------------------------------------
const studioEngineJs = fs.readFileSync(
  path.join(REPO_ROOT, 'anthroforge-app', 'telegram-miniapp', 'studio-engine.js'),
  'utf8',
);
const catalogStartIdx = studioEngineJs.indexOf('const BASE_BODY_PROFILES');
const catalogEndIdx = studioEngineJs.indexOf('const ADULT_PREF_STORAGE_KEY') !== -1
  ? studioEngineJs.indexOf('const ADULT_PREF_STORAGE_KEY')
  : studioEngineJs.indexOf('const state =');
assert.ok(catalogStartIdx !== -1 && catalogEndIdx > catalogStartIdx, 'studio-engine.js: expected BASE_BODY_PROFILES catalog slice');
const uiJsSlice = studioEngineJs.slice(catalogStartIdx, catalogEndIdx);
for (const re of FORBIDDEN_VISIBLE_TERMS) {
  const stringLiterals = [...uiJsSlice.matchAll(/'([^'\\]|\\.)*'|"([^"\\]|\\.)*"/g)].map(m => m[0]);
  for (const lit of stringLiterals) {
    assert.equal(
      re.test(lit),
      false,
      `studio-engine.js: JS catalog literal ${lit} contains forbidden term ${re}`,
    );
  }
}
assert.ok(
  /const card = document\.createElement\('button'\)/.test(studioEngineJs),
  'studio-engine.js: part cards must be created as <button>',
);
assert.ok(
  /const slotEl = document\.createElement\('button'\)/.test(studioEngineJs),
  'studio-engine.js: rig sockets must be created as <button>',
);
assert.ok(
  studioEngineJs.includes('Reset all 36 bones to rest pose') || studioEngineJs.includes('Reset all ${BONE_HIERARCHY.length} bones to rest pose'),
  'studio-engine.js: pose reset toast must report 36 bones',
);

// ---------------------------------------------------------------------------
// 2. Canonical sculpt.js single-source & aria-valuetext checks
// ---------------------------------------------------------------------------
const sculptMini = fs.readFileSync(path.join(REPO_ROOT, 'anthroforge-app', 'telegram-miniapp', 'sculpt.js'), 'utf8');
assert.equal(
  fs.existsSync(path.join(REPO_ROOT, 'anthroforge-v2', 'lib', 'sculpt.js')),
  false,
  'duplicate anthroforge-v2/lib/sculpt.js must not exist (use canonical telegram-miniapp/sculpt.js)',
);
assert.ok(sculptMini.includes('aria-valuetext'), 'sculpt.js sliders must set aria-valuetext');
assert.ok(sculptMini.includes('aria-label="Sculpt brush"'), 'sculpt.js brush select must have aria-label');

// ---------------------------------------------------------------------------
// 3. Shared record.js import modal behavior tests (focus, trap, Escape,
//    backdrop close, error reset, preset clearing stale code, plain errors)
// ---------------------------------------------------------------------------
function makeFakeEl(id, tag = 'div') {
  const listeners = new Map();
  const classes = new Set();
  const attrs = new Map();
  const el = {
    id,
    tagName: tag.toUpperCase(),
    value: '',
    textContent: '',
    disabled: false,
    children: [],
    classList: {
      add(c) { classes.add(c); },
      remove(c) { classes.delete(c); },
      contains(c) { return classes.has(c); },
      toggle(c, force) {
        if (force === undefined) {
          if (classes.has(c)) classes.delete(c); else classes.add(c);
        } else if (force) classes.add(c); else classes.delete(c);
      },
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatch(type, event = {}) {
      const ev = {
        target: el,
        currentTarget: el,
        defaultPrevented: false,
        preventDefault() { this.defaultPrevented = true; },
        ...event,
      };
      for (const fn of listeners.get(type) || []) fn(ev);
      return ev;
    },
    appendChild(child) { this.children.push(child); return child; },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.get(k) || null; },
    focus() { fakeDoc.activeElement = el; el._focusedCount = (el._focusedCount || 0) + 1; },
    querySelectorAll() {
      return [els['af-import-preset'], els['af-import-code'], els['af-import-go'], els['af-import-cancel']];
    },
  };
  return el;
}

const els = {
  'btn-import-sharecode': makeFakeEl('btn-import-sharecode', 'button'),
  'af-import-modal': makeFakeEl('af-import-modal', 'div'),
  'af-import-preset': makeFakeEl('af-import-preset', 'select'),
  'af-import-code': makeFakeEl('af-import-code', 'textarea'),
  'af-import-status': makeFakeEl('af-import-status', 'p'),
  'af-import-go': makeFakeEl('af-import-go', 'button'),
  'af-import-cancel': makeFakeEl('af-import-cancel', 'button'),
};
els['af-import-modal'].classList.add('hidden');

const docListeners = new Map();
const fakeDoc = {
  activeElement: els['btn-import-sharecode'],
  getElementById(id) { return els[id] || null; },
  createElement(tag) { return makeFakeEl('', tag); },
  addEventListener(type, fn) {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
  dispatch(type, event = {}) {
    const ev = {
      defaultPrevented: false,
      preventDefault() { this.defaultPrevented = true; },
      ...event,
    };
    for (const fn of docListeners.get(type) || []) fn(ev);
    return ev;
  },
};

let pendingTimers = [];
const ctx = {
  window: {},
  document: fakeDoc,
  console,
  crypto: globalThis.crypto,
  setTimeout(fn) {
    const id = pendingTimers.length + 1;
    pendingTimers.push({ id, fn });
    return id;
  },
  clearTimeout(id) {
    pendingTimers = pendingTimers.filter(t => t.id !== id);
  },
  TextEncoder,
  TextDecoder,
  Uint8Array,
  Blob,
  CompressionStream,
  DecompressionStream,
  Response,
  atob,
  btoa,
};
ctx.window = ctx;
ctx.globalThis = ctx;
vm.createContext(ctx);

for (const scriptName of ['sharecode.js', 'vocabulary.js', 'presets.js', 'record.js']) {
  const src = fs.readFileSync(path.join(REPO_ROOT, 'anthroforge-app', 'telegram-miniapp', scriptName), 'utf8');
  vm.runInContext(src, ctx, { filename: scriptName });
}

const appliedRecords = [];
const toasts = [];
const helper = ctx.AFRecord.createRecordHelper({
  state: {
    activeSpecies: 'fennec',
    baseBody: 'max',
    equipped: { head: 'head_fennec', ears: 'ears_fennec', torso: 'torso_lithe', armL: 'arm_paw', armR: 'arm_paw', legL: 'leg_digitigrade', legR: 'leg_digitigrade', wings: 'wing_none', tail: 'tail_fennec', pelvis: 'pelvis_smooth' },
    colors: { primary: '#e09f5a', secondary: '#fff3e0', accent: '#3b2314', glow: '#06b6d4', claws: '#d4af37', finish: 'fur' },
    morphs: { height: 1, torso: 1, shoulders: 1, muzzle: 1, ears: 1, limbs: 1, tail: 1, wings: 1 },
    headShape: { width: 1, height: 1, muzzleWidth: 1, muzzleHeight: 1, jawWidth: 1, cheek: 1, brow: 1 },
    headSculpt: {},
    bodyslide: { samson: 0, samuel: 0, samael: 0, glutes: 25, traps: 15, meaner: 20 },
    sos: { length: 1, girth: 1, knot: 25, lift: 0, curve: 12, scrot: 1 },
  },
  source: 'test',
  speciesPresets: { fennec: { label: 'Fennec Fox' } },
  getName: () => 'Test',
  setName: () => {},
  toast: (m) => toasts.push(m),
  onAfterApply: () => appliedRecords.push(true),
});

helper.bindImportModal();

// 3a. Open modal moves focus inside
fakeDoc.activeElement = els['btn-import-sharecode'];
els['btn-import-sharecode'].dispatch('click');
assert.equal(els['af-import-modal'].classList.contains('hidden'), false, 'modal should open');
assert.equal(fakeDoc.activeElement, els['af-import-preset'], 'focus should move to preset select on open');

// 3b. Focus trap wraps Tab from last to first and Shift+Tab from first to last
fakeDoc.activeElement = els['af-import-cancel'];
const tabEv = fakeDoc.dispatch('keydown', { key: 'Tab', shiftKey: false });
assert.equal(tabEv.defaultPrevented, true, 'Tab on last modal element should be trapped');
assert.equal(fakeDoc.activeElement, els['af-import-preset'], 'Tab should wrap to first focusable');

fakeDoc.activeElement = els['af-import-preset'];
const shiftTabEv = fakeDoc.dispatch('keydown', { key: 'Tab', shiftKey: true });
assert.equal(shiftTabEv.defaultPrevented, true, 'Shift+Tab on first modal element should be trapped');
assert.equal(fakeDoc.activeElement, els['af-import-cancel'], 'Shift+Tab should wrap to last focusable');

// 3c. Invalid code shows plain-language recovery message
els['af-import-code'].value = 'not-a-valid-code';
await els['af-import-go'].dispatch('click');
// Allow async handler to settle
await new Promise(r => setTimeout(r, 20));
assert.ok(
  els['af-import-status'].textContent.includes('AF1-'),
  `invalid code should give plain AF1- guidance, got: ${els['af-import-status'].textContent}`,
);

// 3d. Selecting a preset clears stale share-code text and error status
const firstPresetId = els['af-import-preset'].children.find(c => c.value)?.value;
assert.ok(firstPresetId, 'expected at least one canonical preset option');
els['af-import-preset'].value = firstPresetId;
els['af-import-preset'].dispatch('change');
assert.equal(els['af-import-code'].value, '', 'choosing a preset must clear stale share code');
assert.equal(els['af-import-status'].textContent, '', 'choosing a preset must clear stale error status');

// 3e. Submitting with preset succeeds and restores focus after auto-close
await els['af-import-go'].dispatch('click');
await new Promise(r => setTimeout(r, 20));
assert.ok(appliedRecords.length >= 1, 'preset import should apply record');
while (pendingTimers.length) pendingTimers.shift().fn();
assert.equal(els['af-import-modal'].classList.contains('hidden'), true, 'modal should close after successful preset import');
assert.equal(fakeDoc.activeElement, els['btn-import-sharecode'], 'focus should restore to trigger button after close');

// 3f. Escape closes modal, clears error, restores focus
els['btn-import-sharecode'].dispatch('click');
els['af-import-status'].textContent = 'stale error';
const escEv = fakeDoc.dispatch('keydown', { key: 'Escape' });
assert.equal(escEv.defaultPrevented, true, 'Escape should be handled');
assert.equal(els['af-import-modal'].classList.contains('hidden'), true, 'Escape should close modal');
assert.equal(els['af-import-status'].textContent, '', 'closing modal should clear status error');
assert.equal(fakeDoc.activeElement, els['btn-import-sharecode'], 'Escape close should restore focus');

// 3g. Backdrop click closes modal and clears error
els['btn-import-sharecode'].dispatch('click');
els['af-import-status'].textContent = 'stale error 2';
els['af-import-modal'].dispatch('click', { target: els['af-import-modal'] });
assert.equal(els['af-import-modal'].classList.contains('hidden'), true, 'backdrop click should close modal');
assert.equal(els['af-import-status'].textContent, '', 'backdrop close should clear status error');

// 3h. Oversized share code (>1,000,000 chars) rejected with plain message
els['btn-import-sharecode'].dispatch('click');
els['af-import-code'].value = 'AF1-' + 'A'.repeat(1_000_005);
await els['af-import-go'].dispatch('click');
await new Promise(r => setTimeout(r, 20));
assert.ok(
  /too large|1,000,000|limit/i.test(els['af-import-status'].textContent),
  `oversized code should show plain size error, got: ${els['af-import-status'].textContent}`,
);

console.log('test_editor_accessibility: all checks passed');
