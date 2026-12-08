import assert from 'node:assert/strict';
import { test } from 'node:test';

import './locales.mjs';
import * as wide from '../../app/static/js/widemodel.js';
import { setLanguage } from '../../app/static/js/i18n.js';

// The assertions below check the German texts
setLanguage('de');

// A storage like localStorage, only in the test
function storage(start = {}) {
  const values = new Map(Object.entries(start));
  return {
    getItem: (k) => (values.has(k) ? values.get(k) : null),
    setItem: (k, v) => values.set(k, String(v)),
    removeItem: (k) => values.delete(k),
    values,
  };
}

test('the default is off', () => {
  assert.equal(wide.read(() => storage()), false);
  assert.equal(wide.read(() => storage({ [wide.STORAGE_KEY]: '0' })), false);
  assert.equal(wide.read(() => storage({ [wide.STORAGE_KEY]: 'ja' })), false);
});

test('the choice is remembered and read back', () => {
  const s = storage();
  assert.equal(wide.remember(() => s, true), true);
  assert.equal(s.values.get(wide.STORAGE_KEY), '1');
  assert.equal(wide.read(() => s), true);
  assert.equal(wide.remember(() => s, false), true);
  assert.equal(s.values.has(wide.STORAGE_KEY), false);
  assert.equal(wide.read(() => s), false);
});

test('without storage it is off, and nothing throws', () => {
  const locked = () => { throw new Error('SecurityError'); };
  assert.equal(wide.read(locked), false);
  assert.equal(wide.remember(locked, true), false);
  assert.equal(wide.read(() => null), false);
  assert.equal(wide.remember(() => null, true), false);
  const full = { getItem: () => null, setItem: () => { throw new Error('QuotaExceededError'); }, removeItem: () => {} };
  assert.equal(wide.remember(() => full, true), false);
});

test('only wide windows get the wide view', () => {
  assert.equal(wide.possible(wide.MIN_WIDTH_PX - 1), false);
  assert.equal(wide.possible(wide.MIN_WIDTH_PX), true);
  assert.equal(wide.possible(3263), true);
});
