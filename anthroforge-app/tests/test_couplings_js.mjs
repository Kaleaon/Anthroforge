#!/usr/bin/env node
/**
 * Automated Node.js parity harness for telegram-miniapp/couplings.js.
 *
 * Reads a JSON payload from stdin:
 *   {
 *     "sliders": [...],
 *     "couplings": [...],
 *     "bundle_registry": {...},
 *     "cases": [
 *       {
 *         "name": "...",
 *         "raw": {...},
 *         "expected_sliders": {...},
 *         "expected_derived": {...},
 *         "expected_warning_count": 0,
 *         "expected_clean_stamp": true
 *       }
 *     ]
 *   }
 *
 * Exits 0 on full parity within 1e-9, or non-zero with a clear diff.
 */

import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const require = createRequire(import.meta.url);

const couplingsMod = require(path.resolve(__dirname, '../telegram-miniapp/couplings.js'));

const TOL = 1e-9;

function assertCloseMap(label, actual, expected) {
  const keys = new Set([...Object.keys(actual || {}), ...Object.keys(expected || {})]);
  let maxErr = 0;
  for (const k of keys) {
    const a = Number(actual && k in actual ? actual[k] : 0);
    const e = Number(expected && k in expected ? expected[k] : 0);
    const err = Math.abs(a - e);
    if (err > maxErr) maxErr = err;
    if (err > TOL) {
      throw new Error(
        `${label}: key ${JSON.stringify(k)} mismatch: js=${a} vs py=${e} (err=${err})`
      );
    }
  }
  return maxErr;
}

const inputText = fs.readFileSync(0, 'utf8');
const payload = JSON.parse(inputText);

let globalMaxErr = 0;
const results = [];

for (const tc of payload.cases) {
  const out = couplingsMod.evaluateEffectiveVector(
    payload.sliders,
    payload.couplings,
    tc.raw || {}
  );
  const sErr = assertCloseMap(`${tc.name}.sliders`, out.sliders, tc.expected_sliders);
  const dErr = assertCloseMap(`${tc.name}.derived`, out.derived, tc.expected_derived);
  globalMaxErr = Math.max(globalMaxErr, sErr, dErr);

  if (typeof tc.expected_warning_count === 'number') {
    if (out.warnings.length !== tc.expected_warning_count) {
      throw new Error(
        `${tc.name}.warnings: expected ${tc.expected_warning_count}, got ${out.warnings.length} ` +
        `(${JSON.stringify(out.warnings.map((w) => w.message))})`
      );
    }
  }

  const prov = couplingsMod.evaluateProvenance(payload.sliders, out.sliders);
  if (typeof tc.expected_clean_stamp === 'boolean') {
    if (prov.clean_stamp_eligible !== tc.expected_clean_stamp) {
      throw new Error(
        `${tc.name}.provenance: expected clean_stamp_eligible=${tc.expected_clean_stamp}, ` +
        `got ${prov.clean_stamp_eligible} (study_only=${JSON.stringify(prov.study_only_sliders)})`
      );
    }
  }

  let morphInfo = null;
  if (payload.bundle_registry) {
    morphInfo = couplingsMod.computeMorphTargetInfluences(out.sliders, payload.bundle_registry);
  }

  results.push({
    name: tc.name,
    max_err: Math.max(sErr, dErr),
    warnings: out.warnings.length,
    clean_stamp_eligible: prov.clean_stamp_eligible,
    applied_count: morphInfo ? morphInfo.applied.length : 0,
    unapplied_count: morphInfo ? morphInfo.unapplied.length : 0,
  });
}

process.stdout.write(JSON.stringify({ ok: true, global_max_err: globalMaxErr, cases: results }, null, 2) + '\n');
