import assert from 'node:assert/strict';
import { test } from 'node:test';

import './locales.mjs';
import * as contrast from '../../app/static/js/contrastmodel.js';
import { setLanguage } from '../../app/static/js/i18n.js';

// The assertions below check the German texts
setLanguage('de');

const FAINT = { black: 140, paper: [252, 242, 212], white: [238, 222, 183] };
const page = (kind, faint = FAINT) => ({ id: 1, faint, contrast: kind });

// The mapping that filter, AI image and PDF compute: colour value 0–255 in, 0–255 out
function compose(values, channel, single) {
  const { gradient, offset } = values[channel];
  return Math.round(Math.min(1, Math.max(0, (gradient * single) / 255 + offset)) * 255);
}

test('kind: the default is white, unknown values too', () => {
  assert.equal(contrast.kind({}), 'white');
  assert.equal(contrast.kind({ contrast: 'bunt' }), 'white');
  assert.equal(contrast.kind({ contrast: 'paper' }), 'paper');
  assert.deepEqual(['white', 'paper', 'off'].map(contrast.nextKind), ['paper', 'off', 'white']);
  assert.equal(contrast.isEnhanced(page('white')), true);
  assert.equal(contrast.isEnhanced(page('off')), false);
  assert.equal(contrast.isEnhanced(page('white', null)), false);
});

test('levels as on the server (app/contrast.py)', () => {
  assert.deepEqual(contrast.levels(page('white')), [140, 238, 222, 183]);
  assert.equal(contrast.levels(page('off')), null);
  assert.equal(contrast.levels(page('white', null)), null);
  // tests/test_contrast.py checks the same numbers (test_documents_carry_the_contrast)
  const color = contrast.levels(page('paper'));
  assert.equal(color[0], 140);
  [253.3, 247.5, 226.6].forEach((expected, k) => assert.ok(Math.abs(color[k + 1] - expected) <= 0.11, `Kanal ${k}: ${color[k + 1]}`));
});

test('filter: white makes the paper white, the black point becomes black', () => {
  const values = contrast.filterValues(page('white'));
  assert.deepEqual([0, 1, 2].map((k) => compose(values, k, FAINT.white[k])), [255, 255, 255]);
  assert.deepEqual([0, 1, 2].map((k) => compose(values, k, 140)), [0, 0, 0]);
  assert.deepEqual([0, 1, 2].map((k) => compose(values, k, 100)), [0, 0, 0], 'dunkler als der Schwarzpunkt bleibt schwarz');
  assert.equal(compose(values, 0, 189), 128, 'dazwischen linear');
});

test('filter: paper colour leaves the paper as it is', () => {
  const values = contrast.filterValues(page('paper'));
  [0, 1, 2].forEach((k) => assert.ok(Math.abs(compose(values, k, FAINT.paper[k]) - FAINT.paper[k]) <= 1));
  assert.deepEqual([0, 1, 2].map((k) => compose(values, k, 140)), [0, 0, 0]);
  assert.equal(contrast.filterValues(page('off')), null);
});

test('description for the preview', () => {
  assert.equal(contrast.description(page('white')), 'Kontrast verbessert, Papier wird weiß');
  assert.equal(contrast.description(page('paper')), 'Kontrast verbessert, Papierfarbe bleibt');
  assert.equal(contrast.description(page('off')), 'Blasse Seite erkannt, Kontrast nicht verbessert');
  assert.equal(contrast.description({ id: 2, faint: null }), '');
});
