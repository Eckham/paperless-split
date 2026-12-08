import assert from 'node:assert/strict';
import { test } from 'node:test';

import './locales.mjs';
import { cleanName, inboxHints, origin, originExtra, renamable } from '../../app/static/js/inboxmodel.js';
import { setLanguage } from '../../app/static/js/i18n.js';

// The assertions below check the German texts
setLanguage('de');

test('renaming works until the import starts', () => {
  for (const status of ['scan', 'preparing', 'analyzing', 'review']) assert.equal(renamable(status), true, status);
  for (const status of ['importing', 'imported', 'failed']) assert.equal(renamable(status), false, status);
});

test('batch name is cleaned as on the server', () => {
  assert.equal(cleanName('  Ordner   Rente\t2015 \n'), 'Ordner Rente 2015');
  assert.equal(cleanName('   '), '');
  assert.equal(cleanName(undefined), '');
});

test('origin per source', () => {
  const folder = { source: 'inbox', mode: 'single', status: 'review', source_file: 'p_split_20261127_143210.pdf' };
  assert.equal(origin(folder), 'Aus dem Eingangsordner');
  assert.equal(originExtra(folder), 'p_split_20261127_143210.pdf');
  assert.equal(originExtra({ ...folder, source_file: '' }), 'Datei vom Dokumentenscanner');

  assert.equal(origin({ source: 'scanner', status: 'scan' }), 'Scan begonnen');
  assert.equal(origin({ source: 'scanner', status: 'review' }), 'Gescannt');
  assert.equal(origin({ source: 'upload', status: 'review' }), 'Hochgeladen');
  assert.equal(originExtra({ source: 'upload', mode: 'two_pass' }), 'beidseitig, 2 Durchläufe');
  assert.equal(originExtra({ source: 'upload', mode: 'single' }), 'einseitig');
});

test('hints about the inbox folder', () => {
  assert.deepEqual(inboxHints(null), { arriving: null, rejected: null });
  assert.deepEqual(inboxHints({ active: false, waiting: 3, rejected: [{ name: 'a', reason: 'b' }] }), { arriving: null, rejected: null });
  assert.deepEqual(inboxHints({ active: true, waiting: 0, rejected: [] }), { arriving: null, rejected: null });

  const singlePdf = inboxHints({ active: true, waiting: 1, rejected: [] });
  assert.match(singlePdf.arriving, /gerade eine Datei/);
  assert.match(inboxHints({ active: true, waiting: 3, rejected: [] }).arriving, /gerade 3 Dateien/);

  const listing = [{ name: 'neu.pdf', reason: 'Die Datei ist unvollständig angekommen.' }, { name: 'alt.pdf', reason: 'x' }];
  const several = inboxHints({ active: true, waiting: 0, rejected: listing });
  assert.equal(several.arriving, null);
  assert.equal(several.rejected.title, '2 Dateien aus dem Eingangsordner wurden nicht übernommen');
  assert.equal(several.rejected.text, 'neu.pdf: Die Datei ist unvollständig angekommen.');
  assert.equal(inboxHints({ active: true, waiting: 0, rejected: listing.slice(1) }).rejected.title, '1 Datei aus dem Eingangsordner wurde nicht übernommen');
});
