import assert from 'node:assert/strict';
import { test } from 'node:test';

import './locales.mjs';
import { largeView, situation, disturbanceText } from '../../app/static/js/scanmodel.js';
import { setLanguage } from '../../app/static/js/i18n.js';

// The assertions below check the German texts
setLanguage('de');

function batch(mode, bundle, run = {}) {
  return {
    mode,
    scan: {
      bundles: bundle.map(([front, back]) => ({ front, back })),
      run: { side: 'front', running: false, cancel: false, outcome: '', message: '', ...run },
    },
  };
}

test('empty batch: bundle 1 is ready', () => {
  const l = situation(batch('two_pass', []), false);
  assert.deepEqual([l.no, l.condition, l.newBundle, l.completeBundles.length], [1, 'ready', true, 0]);
  assert.equal(l.disturbance, null);
});

test('two-sided: states of the last bundle', () => {
  assert.equal(situation(batch('two_pass', [[12, 0]]), false).condition, 'flip');
  assert.equal(situation(batch('two_pass', [[12, 11]]), false).condition, 'mismatch');
  assert.equal(situation(batch('two_pass', [[11, 12]]), false).condition, 'too_many');
  assert.equal(situation(batch('two_pass', [[12, 12]]), false).condition, 'complete');
  assert.equal(situation(batch('two_pass', [[12, 5]], { side: 'back', running: true }), false).condition, 'scanning_now');
});

test('finished bundles come before the current one', () => {
  const l = situation(batch('two_pass', [[25, 25], [12, 0]]), false);
  assert.deepEqual([l.no, l.completeBundles.length, l.current.front, l.newBundle], [2, 1, 12, false]);
});

test('"Next bundle" shows an empty bundle until the scan starts', () => {
  const s = batch('two_pass', [[25, 25]]);
  assert.deepEqual([situation(s, false).no, situation(s, false).condition], [1, 'complete']);
  const l = situation(s, true);
  assert.deepEqual([l.no, l.condition, l.newBundle, l.completeBundles.length], [2, 'ready', true, 1]);
  // Only a complete bundle can be finished this way
  assert.equal(situation(batch('two_pass', [[25, 24]]), true).condition, 'mismatch');
  // While the scanner runs, the server's state counts
  assert.equal(situation(batch('two_pass', [[25, 25]], { running: true }), true).condition, 'scanning_now');
});

test('one-sided: every pass is a finished bundle', () => {
  const l = situation(batch('single', [[20, 0], [7, 0]]), false);
  assert.deepEqual([l.no, l.condition, l.two_pass, l.completeBundles.length], [2, 'complete', false, 1]);
});

test('a problem of the last pass stays with its bundle, not the new one', () => {
  const jam = { side: 'front', outcome: 'jam', message: 'Papierstau im Einzug.' };
  const l = situation(batch('two_pass', [[7, 0]], jam), false);
  assert.deepEqual([l.condition, l.disturbance.outcome, l.side], ['flip', 'jam', 'front']);
  // After "feeder empty" there is an empty bundle on the server
  const empty = situation(batch('two_pass', [[25, 25], [0, 0]], { outcome: 'empty', message: 'Im Einzug liegt kein Papier.' }), false);
  assert.deepEqual([empty.no, empty.condition, empty.disturbance.outcome, empty.completeBundles.length], [2, 'ready', 'empty', 1]);
  assert.equal(situation(batch('two_pass', [[25, 25]], { outcome: 'cancelled' }), true).disturbance, null);
  assert.equal(situation(batch('two_pass', [[5, 0]], { ...jam, running: true }), false).disturbance, null);
});

test('texts for problems', () => {
  const jam = disturbanceText({ outcome: 'jam', message: 'Papierstau im Einzug.' }, 7);
  assert.equal(jam.kind, 'pending');
  assert.equal(jam.title, 'Scan unterbrochen nach 7 Seiten');
  assert.match(jam.text, /^Papierstau im Einzug\. Die gescannten Seiten bleiben erhalten/);

  const empty = disturbanceText({ outcome: 'empty', message: 'Im Einzug liegt kein Papier.' }, 0);
  assert.deepEqual([empty.kind, empty.title], ['error', 'Im Einzug liegt kein Papier']);
  assert.equal(empty.text, 'Blätter bis zum Anschlag einlegen und erneut starten.'); // message not doubled

  const cancelled = disturbanceText({ outcome: 'cancelled', message: 'Der Scan wurde abgebrochen.' }, 1);
  assert.equal(cancelled.title, 'Scan abgebrochen nach 1 Seite');
  assert.ok(!cancelled.text.includes('Der Scan wurde abgebrochen.'));
  const rerun = disturbanceText({ outcome: 'cancelled', message: 'Der Scan wurde durch einen Neustart des Dienstes unterbrochen.' }, 4);
  assert.match(rerun.text, /^Der Scan wurde durch einen Neustart/);

  const foreign = disturbanceText({ outcome: 'unknown', message: 'Etwas ging schief.' }, 0);
  assert.deepEqual([foreign.kind, foreign.title, foreign.text], ['error', 'Scannen nicht möglich', 'Etwas ging schief.']);
});

test('large view: title and browsing within one side', () => {
  const s = batch('two_pass', [[25, 25], [3, 2]]);
  const middle = largeView(s, { bundleNo: 2, side: 'front', page: 2 });
  assert.equal(middle.title, 'Bündel 2 · Vorderseiten · Seite 2 von 3');
  assert.deepEqual(middle.prev, { bundleNo: 2, side: 'front', page: 1 });
  assert.deepEqual(middle.next, { bundleNo: 2, side: 'front', page: 3 });

  const last = largeView(s, { bundleNo: 2, side: 'back', page: 2 });
  assert.equal(last.title, 'Bündel 2 · Rückseiten · Seite 2 von 2');
  assert.equal(last.next, null);
  assert.equal(largeView(s, { bundleNo: 1, side: 'front', page: 1 }).prev, null);

  // Pages that do not exist (any more), for instance after "discard"
  assert.equal(largeView(s, { bundleNo: 2, side: 'back', page: 3 }), null);
  assert.equal(largeView(s, { bundleNo: 3, side: 'front', page: 1 }), null);
  assert.equal(largeView(s, { bundleNo: 1, side: 'front', page: 0 }), null);

  assert.equal(largeView(batch('single', [[4, 0]]), { bundleNo: 1, side: 'front', page: 4 }).title, 'Bündel 1 · Seiten · Seite 4 von 4');
});

test('flatbed: bundle in reading order, without back sides', () => {
  const flatbed = (pages) => ({ front: pages, back: 0, flatbed: true });
  const s = batch('two_pass', []);
  s.scan.bundles = [{ front: 5, back: 5, flatbed: false }, flatbed(3)];
  const l = situation(s, false);
  assert.deepEqual([l.no, l.condition, l.flatbed, l.completeBundles.length], [2, 'flatbed', true, 1]);
  // A flatbed bundle is complete: "Next bundle" is possible
  assert.deepEqual([situation(s, true).no, situation(s, true).condition, situation(s, true).flatbed], [3, 'ready', false]);
  assert.equal(largeView(s, { bundleNo: 2, side: 'front', page: 2 }).title, 'Bündel 2 · Vorlagenglas · Seite 2 von 3');
  assert.equal(largeView(s, { bundleNo: 1, side: 'front', page: 2 }).title, 'Bündel 1 · Vorderseiten · Seite 2 von 5');

  // While the scanner runs, the source of the run counts: the first page from the flatbed is on its way
  const first = batch('two_pass', [], { running: true, source: 'flatbed' });
  first.scan.bundles = [flatbed(0)];
  assert.deepEqual([situation(first, false).condition, situation(first, false).flatbed], ['scanning_now', true]);
  // An empty flatbed bundle after a problem is ready for both sources again
  const empty = batch('two_pass', [], { outcome: 'error', source: 'flatbed', message: 'Der Scanner hat vom Vorlagenglas keine Seite geliefert.' });
  empty.scan.bundles = [flatbed(0)];
  assert.deepEqual([situation(empty, false).condition, situation(empty, false).flatbed, situation(empty, false).disturbance.outcome], ['ready', false, 'error']);
});
