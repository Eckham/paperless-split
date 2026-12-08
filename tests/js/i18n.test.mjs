// Multilingual interface: catalogues, t(), language detection and texts of the models in English.

import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';

import { fmt } from '../../app/static/js/dom.js';
import { hint as rangeHint, divideQuestion } from '../../app/static/js/rangemodel.js';
import { inboxHints, origin } from '../../app/static/js/inboxmodel.js';
import { description, name as contrastName } from '../../app/static/js/contrastmodel.js';
import { largeView, disturbanceText } from '../../app/static/js/scanmodel.js';
import { tally, hint as sortHint, confirmation } from '../../app/static/js/sortmodel.js';
import { FOLDERS } from './locales.mjs';
import { DEFAULT, detect, languages, locale, setLanguage, language, t } from '../../app/static/js/i18n.js';

const CATALOGS = Object.fromEntries(Object.entries(FOLDERS).map(([code, f]) => [code, f.ui]));
const LANGUAGES = Object.keys(CATALOGS);

const JS = new URL('../../app/static/js/', import.meta.url).pathname;

/** All leaves of a catalogue as { 'a.b.c': value }; a plural ({ one, other }) counts as one leaf. */
function sheets(catalog, front = '') {
  const excluded = {};
  for (const [key, value] of Object.entries(catalog)) {
    const path = front ? `${front}.${key}` : key;
    if (typeof value === 'object' && !('other' in value)) Object.assign(excluded, sheets(value, path));
    else excluded[path] = value;
  }
  return excluded;
}

const placeholders = (text) => new Set([...String(text).matchAll(/\{(\w+)\}/g)].map((m) => m[1]));
const forms = (value) => (typeof value === 'object' ? Object.values(value) : [value]);

/** All JS files of the interface except the catalogues. */
function sources() {
  const files = [];
  for (const folder of ['', 'views']) {
    for (const name of readdirSync(join(JS, folder))) if (name.endsWith('.js')) files.push(join(JS, folder, name));
  }
  return files.map((file) => readFileSync(file, 'utf-8'));
}

test('every catalogue has the same keys, placeholders and plural forms', () => {
  const base = sheets(CATALOGS[DEFAULT]);
  for (const code of LANGUAGES) {
    const others = sheets(CATALOGS[code]);
    // The plural forms a language needs come from its locale (Polish needs few and many, Japanese only other)
    const needed = new Intl.PluralRules(FOLDERS[code].meta.locale).resolvedOptions().pluralCategories;
    assert.deepEqual(Object.keys(others).sort(), Object.keys(base).sort(), code);
    for (const [key, value] of Object.entries(base)) {
      const foreign = others[key];
      assert.equal(typeof foreign, typeof value, `${code}: ${key}`);
      if (typeof value === 'object') {
        for (const form of needed) assert.ok(form in foreign, `${code}: ${key} needs the form ${form}`);
      }
      const wanted = new Set(forms(value).flatMap((f) => [...placeholders(f)]));
      const is = new Set(forms(foreign).flatMap((f) => [...placeholders(f)]));
      // {n} may be missing in the singular ("1 page")
      wanted.delete('n');
      is.delete('n');
      assert.deepEqual(is, wanted, `${code}: placeholders of ${key}`);
    }
  }
});

test('every language folder has a name and a locale Intl knows', () => {
  assert.ok(LANGUAGES.includes(DEFAULT));
  assert.deepEqual(languages(), LANGUAGES);
  for (const [code, { meta }] of Object.entries(FOLDERS)) {
    assert.ok(meta.name, code);
    assert.equal(Intl.getCanonicalLocales(meta.locale)[0].slice(0, 2).toLowerCase(), code);
  }
});

test('every fixed key in the code is in the catalogue', () => {
  const base = sheets(CATALOGS[DEFAULT]);
  const inUse = new Set(sources().flatMap((text) => [...text.matchAll(/\bt\('([a-z_.]+)'/g)].map((m) => m[1])));
  assert.ok(inUse.size > 100);
  for (const key of inUse) assert.ok(key in base, `fehlt im Katalog: ${key}`);
  // Keys the code assembles from values
  const assembled = [
    ...['loaded', 'empty', 'jam', 'open', 'running', 'unknown'].map((w) => `scanner.feeder.${w}`),
    ...['empty', 'jam', 'cancelled', 'limit', 'busy', 'unreachable', 'error'].flatMap((w) => [`scan.disturbance.${w}.title`, `scan.disturbance.${w}.advice`]),
    ...['imported', 'running', 'waiting', 'duplicate', 'failed'].map((w) => `import.doc.${w}`),
    ...['manual', 'auto', 'none'].map((w) => `import.${w}`),
    ...['blank_page', 'separator_sheet', 'by_hand'].map((w) => `review.removed_reason.${w}`),
    ...['high', 'medium', 'low'].map((w) => `review.confidence.${w}`),
    ...['low', 'medium', 'high', 'xhigh', 'max'].map((w) => `settings.effort.${w}`),
    ...['white', 'paper', 'off'].map((w) => `contrast.name.${w}`),
    ...['pages_running', 'pages_done', 'range_running', 'range_done'].map((w) => `sort.step.${w}`),
    ...['anthropic', 'openai', 'compatible', 'ollama'].flatMap((w) => [`ai.target.${w}`, `ai.connection.${w}`]),
    ...['anthropic', 'openai', 'ollama'].map((w) => `ai.provider.${w}`),
    'ai.key_invalid', 'ai.model_unsuitable',
  ];
  for (const key of assembled) assert.ok(key in base, `fehlt im Katalog: ${key}`);
});

test('fixed texts of the page (data-t) are in the catalogue', () => {
  const html = readFileSync(new URL('../../app/static/index.html', import.meta.url), 'utf-8');
  const base = sheets(CATALOGS[DEFAULT]);
  const key = [...html.matchAll(/data-t(?:-aria-label)?="([a-z_.]+)"/g)].map((m) => m[1]);
  assert.ok(key.length >= 4);
  for (const s of key) assert.ok(s in base, s);
});

test('language at start: remembered, else browser, else the default', () => {
  assert.equal(detect('en', ['de-DE']), 'en');
  assert.equal(detect(null, ['en-US', 'de']), 'en');
  assert.equal(detect(null, ['fr-FR', 'de-AT', 'en']), 'de');
  assert.equal(detect('fr', ['fr-FR']), 'en');
  assert.equal(detect(null, []), 'en');
  assert.equal(detect(undefined, undefined), 'en');
  assert.equal(detect(null, ['fr-FR'], ['de', 'en', 'fr']), 'fr'); // a language that is only a folder
  assert.equal(language(), 'en'); // without a browser
});

test('t(): placeholders, plural, fallback', () => {
  setLanguage('de', { rememberChoice: false });
  assert.equal(t('quantity.pages', { n: 1 }), '1 Seite');
  assert.equal(t('quantity.pages', { n: 0 }), '0 Seiten');
  assert.equal(t('batches.imported_count', { imported: 3, total: 5 }), '3 von 5 importiert');
  assert.equal(t('gibt.es.nicht'), 'gibt.es.nicht');
  assert.equal(t('batches.preview', { done: 1 }), 'Vorschau: Seite 1 von {total}'); // a missing value stays visible
  setLanguage('en', { rememberChoice: false });
  try {
    assert.equal(t('quantity.pages', { n: 1 }), '1 page');
    assert.equal(t('quantity.documents', { n: 2 }), '2 documents');
    assert.equal(t('fmt.usd', { amount: '0.12' }), '$0.12');
    assert.equal(locale(), 'en-GB');
  } finally {
    setLanguage('de', { rememberChoice: false });
  }
});

test('formats follow the language', () => {
  assert.equal(fmt.usd(1234.5), '1.234,50 $');
  assert.equal(fmt.degrees(-0.84), '0,8°');
  assert.equal(fmt.day('2026-12-01T10:00:00+01:00'), '01.12.2026');
  setLanguage('en', { rememberChoice: false });
  try {
    assert.equal(fmt.usd(1234.5), '$1,234.50');
    assert.equal(fmt.degrees(-0.84), '0.8°');
    assert.equal(fmt.percent(0.005), '0.5%');
    assert.equal(fmt.day('2026-12-01T10:00:00+01:00'), '01/12/2026');
    assert.equal(fmt.pages(3), '3 pages');
  } finally {
    setLanguage('de', { rememberChoice: false });
  }
});

test('texts of the models in English', () => {
  setLanguage('en', { rememberChoice: false });
  try {
    assert.equal(origin({ source: 'inbox' }), 'From the inbox folder');
    assert.equal(inboxHints({ active: true, waiting: 2, rejected: [] }).arriving,
      'The document scanner is sending 2 files. The batches will appear here as soon as they have fully arrived.');
    assert.equal(tally({ moved: [{ id: 1 }], rotated: [{ id: 2 }, { id: 3 }] }), '1 page moved, 2 pages rotated');
    assert.match(confirmation(), /^The AI puts all pages/);
    assert.equal(sortHint({ error: 'The AI API cannot be reached.' }).text,
      'The AI API cannot be reached. The batch is unchanged, including split points and titles.');
    assert.equal(contrastName('paper'), 'Paper colour');
    assert.equal(description({ faint: {}, contrast: 'off' }), 'Faint page detected, contrast not enhanced');
    // The server's message already arrives in English: "cancelled" is a duplicate then and is left out
    const cancelled = disturbanceText({ outcome: 'cancelled', message: 'The scan was cancelled.' }, 3);
    assert.equal(cancelled.title, 'Scan cancelled after 3 pages');
    assert.ok(!cancelled.text.includes('The scan was cancelled.'));
    const batch = { mode: 'two_pass', scan: { bundles: [{ front: 2, back: 2 }] } };
    assert.equal(largeView(batch, { bundleNo: 1, side: 'back', page: 1 }).title, 'Bundle 1 · Back sides · page 1 of 2');
    const pages = [{ id: 1 }, { id: 2 }, { id: 3 }];
    assert.equal(rangeHint(pages, { from_page: 1, to_page: 2 }).title, 'Range marked: page 1 to page 2 (2 pages)');
    const question = divideQuestion(3, { staying: 2, moving: 1, name: 'Ordner (Teil 2)' }, true);
    assert.equal(question.text, '2 pages before it stay in this batch. 1 page from page 3 becomes the new batch “Ordner (Teil 2)”. It will then appear in the batch overview, ready for review.');
  } finally {
    setLanguage('de', { rememberChoice: false });
  }
});

test('a language with gaps shows the English text, loadLanguage fetches it and English once', async () => {
  const { addCatalog, loadLanguage, setLanguages, languageList } = await import('../../app/static/js/i18n.js');
  const before = languageList();
  const fetched = [];
  setLanguages([...before, { code: 'xx', name: 'Test', locale: 'en-GB' }]);
  try {
    await loadLanguage('xx', async (code) => {
      fetched.push(code);
      return { header: { batches: 'Xbatches' } };
    });
    assert.deepEqual(fetched, ['xx']); // English is there already
    setLanguage('xx', { rememberChoice: false });
    assert.equal(t('header.batches'), 'Xbatches');
    assert.equal(t('header.settings'), 'Settings');
  } finally {
    setLanguages(before);
    addCatalog('xx', undefined);
    setLanguage('de', { rememberChoice: false });
  }
});
