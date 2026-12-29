#!/usr/bin/env node
// Repeatable Tailwind 3.4.17 build script for Studio v2 (anthroforge_3d_pro_v2.html).
// Scans Studio v2 markup/templates and ../anthroforge-app/telegram-miniapp/sculpt.js, compiles minified CSS with
// Tailwind 3.4.17, and updates (or checks via --check) <style id="tailwind-built">.
//
// Usage:
//   node anthroforge-v2/scripts/build_tailwind.mjs          # regenerate in-place
//   node anthroforge-v2/scripts/build_tailwind.mjs --check  # verify up-to-date (exit 1 if stale)

import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
const V2_DIR = path.resolve(SCRIPT_DIR, '..');
const HTML_PATH = path.join(V2_DIR, 'anthroforge_3d_pro_v2.html');
const SCULPT_PATH = path.resolve(V2_DIR, '..', 'anthroforge-app', 'telegram-miniapp', 'sculpt.js');
const ENGINE_PATH = path.resolve(V2_DIR, '..', 'anthroforge-app', 'telegram-miniapp', 'studio-engine.js');
const HEAD_EXPR_PATH = path.resolve(V2_DIR, '..', 'anthroforge-app', 'telegram-miniapp', 'head_expressions.js');

const STYLE_BLOCK_RE = /<style id="tailwind-built">[\s\S]*?<\/style>/;
const PLAY_CDN_RE = /<script\s+src=["']https:\/\/cdn\.tailwindcss\.com\/3\.4\.17["']\s*><\/script>/;

const HEADER_COMMENT = [
  '/* Tailwind 3.4.17 compiled at build time from Studio v2 markup, ../anthroforge-app/telegram-miniapp/sculpt.js, ../anthroforge-app/telegram-miniapp/studio-engine.js, and ../anthroforge-app/telegram-miniapp/head_expressions.js',
  '   (replaces runtime Play CDN JIT). Regenerate: node anthroforge-v2/scripts/build_tailwind.mjs */',
].join('\n');

const checkOnly = process.argv.includes('--check');

function compileTailwindCss(htmlSource, contentPaths) {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'af-tailwind-'));
  try {
    // Strip any existing precompiled CSS block so dead utilities are not self-retained.
    const strippedHtml = htmlSource.replace(STYLE_BLOCK_RE, '');
    const tmpHtml = path.join(tmpDir, 'studio.html');
    const tmpInput = path.join(tmpDir, 'input.css');
    const tmpOutput = path.join(tmpDir, 'output.css');

    fs.writeFileSync(tmpHtml, strippedHtml, 'utf8');
    fs.writeFileSync(
      tmpInput,
      '@tailwind base;\n@tailwind components;\n@tailwind utilities;\n',
      'utf8',
    );

    const contentArg = [tmpHtml, ...contentPaths].join(',');
    execFileSync(
      'npx',
      [
        '--yes',
        'tailwindcss@3.4.17',
        '-i',
        tmpInput,
        '-o',
        tmpOutput,
        '--content',
        contentArg,
        '--minify',
      ],
      { cwd: tmpDir, stdio: ['ignore', 'pipe', 'pipe'] },
    );

    return fs.readFileSync(tmpOutput, 'utf8').trim();
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
}

const originalHtml = fs.readFileSync(HTML_PATH, 'utf8');
const compiledCss = compileTailwindCss(originalHtml, [SCULPT_PATH, ENGINE_PATH, HEAD_EXPR_PATH]);
const styleBlock = `<style id="tailwind-built">\n${HEADER_COMMENT}\n${compiledCss}\n</style>`;

let updatedHtml;
if (STYLE_BLOCK_RE.test(originalHtml)) {
  updatedHtml = originalHtml.replace(STYLE_BLOCK_RE, () => styleBlock);
} else if (PLAY_CDN_RE.test(originalHtml)) {
  updatedHtml = originalHtml.replace(PLAY_CDN_RE, () => styleBlock);
} else {
  throw new Error(
    `Could not find <style id="tailwind-built"> or Play CDN <script> tag in ${HTML_PATH}`,
  );
}

if (checkOnly) {
  if (updatedHtml !== originalHtml) {
    console.error(
      `STALE: ${path.relative(process.cwd(), HTML_PATH)} <style id="tailwind-built"> is out of date. Run: node anthroforge-v2/scripts/build_tailwind.mjs`,
    );
    process.exit(1);
  }
  console.log(
    `OK: ${path.relative(process.cwd(), HTML_PATH)} <style id="tailwind-built"> is up to date (${Buffer.byteLength(compiledCss, 'utf8')} bytes).`,
  );
  process.exit(0);
}

fs.writeFileSync(HTML_PATH, updatedHtml, 'utf8');
console.log(
  `Updated ${path.relative(process.cwd(), HTML_PATH)} with <style id="tailwind-built"> (${Buffer.byteLength(compiledCss, 'utf8')} bytes).`,
);
