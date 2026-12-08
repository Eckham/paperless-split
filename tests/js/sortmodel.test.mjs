import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  tally, progressText, hint, isApplied, isRange, stepTitle, pageRemark, sortingNow, overviewText,
} from '../../app/static/js/sortmodel.js';
import './locales.mjs';
import { setLanguage } from '../../app/static/js/i18n.js';

// The assertions below check the German texts
setLanguage('de');

const BEFORE = [{ id: 1 }, { id: 2 }, { id: 3 }];
const SORTED = {
  running: false,
  before: BEFORE,
  moved: [{ id: 3, reason: 'Seitenzählung 2 von 3, lag hinter 3 von 3' }, { id: 7, reason: '' }, { id: 9, reason: 'Rückseite lag vor der Vorderseite' }],
  rotated: [{ id: 5, degrees: 180 }, { id: 6, degrees: 270 }, { id: 9, degrees: 180 }],
  unchanged: false,
  error: '',
};

test('the sort only counts as applied with a saved state', () => {
  assert.equal(isApplied(null), false);
  assert.equal(isApplied({ before: [] }), false);
  assert.equal(isApplied(SORTED), true);
});

test('the tally names only what occurred', () => {
  assert.equal(tally(SORTED), '3 Seiten umsortiert, 3 Seiten gedreht');
  assert.equal(tally({ moved: [{ id: 1, reason: '' }], rotated: [] }), '1 Seite umsortiert');
  assert.equal(tally({ moved: [], rotated: [{ id: 1, degrees: 180 }] }), '1 Seite gedreht');
});

test('hint of the review per outcome', () => {
  assert.equal(hint(null), null);
  assert.equal(hint({ ...SORTED, running: true }), null);

  const sorted = hint(SORTED);
  assert.equal(sorted.kind, 'sorted');
  assert.equal(sorted.title, 'Die KI hat den Stapel sortiert: 3 Seiten umsortiert, 3 Seiten gedreht');

  const error = hint({ running: false, before: [], moved: [], rotated: [], error: 'Die Anthropic-API ist nicht erreichbar.' });
  assert.equal(error.kind, 'error');
  assert.equal(error.text, 'Die Anthropic-API ist nicht erreichbar. Der Stapel ist unverändert, auch Trennstellen und Bezeichnungen.');

  const same = hint({ running: false, before: [], moved: [], rotated: [], unchanged: true, error: '' });
  assert.equal(same.kind, 'good');
  assert.equal(same.title, 'Die Seiten liegen schon in Lesereihenfolge');

  // undone or settled by the next change: nothing left to report
  assert.equal(hint({ running: false, before: [], moved: [], rotated: [], unchanged: false, error: '' }), null);
});

test('remark per page', () => {
  assert.equal(pageRemark(SORTED, 1), null);
  assert.deepEqual(pageRemark(SORTED, 3), { badge: 'Umsortiert', title: 'Von der KI umsortiert', text: 'Seitenzählung 2 von 3, lag hinter 3 von 3' });
  assert.equal(pageRemark(SORTED, 7).text, 'Die KI hat keinen Grund genannt');
  assert.deepEqual(pageRemark(SORTED, 5), { badge: 'Gedreht', title: 'Von der KI gedreht', text: 'Stand kopf, um 180° gedreht' });
  assert.equal(pageRemark(SORTED, 6).text, 'Lag quer, um 90° gedreht');
  assert.deepEqual(pageRemark(SORTED, 9), {
    badge: 'Umsortiert, gedreht', title: 'Von der KI umsortiert und gedreht', text: 'Rückseite lag vor der Vorderseite. Stand kopf, um 180° gedreht',
  });
  // without a saved state no badges
  assert.equal(pageRemark({ ...SORTED, before: [] }, 3), null);
  assert.equal(pageRemark(null, 3), null);
});

test('sort and analysis share the status "analyzing"', () => {
  assert.equal(sortingNow({ status: 'analyzing', progress: { step: 'sorting' } }), true);
  assert.equal(sortingNow({ status: 'analyzing', progress: { step: 'ai' } }), false);
  assert.equal(sortingNow({ status: 'review', progress: { step: 'sorting' } }), false);
  assert.equal(sortingNow({ status: 'analyzing' }), false);
});

test('progress in processing view and overview', () => {
  assert.equal(progressText({ step: 'sorting', done: 0, total: 0 }, 'claude-haiku-5-5'), 'beginnt · Modell claude-haiku-5-5');
  assert.equal(progressText({ done: 8, total: 11 }, 'claude-haiku-5-5'), 'Seite 8 von 11 gelesen · Modell claude-haiku-5-5. Danach bestimmt die KI die Reihenfolge.');
  assert.match(progressText({ done: 11, total: 11 }, 'm'), /^Alle 11 Seiten gelesen\./);
  assert.equal(overviewText({}), 'Sortierung beginnt');
  assert.equal(overviewText({ done: 40, total: 88 }), 'Sortieren: Seite 40 von 88');
  assert.equal(overviewText({ done: 88, total: 88 }), 'Sortieren: Reihenfolge wird bestimmt');
});

test('sort of a range', () => {
  const page_range = { ...SORTED, page_range: [3, 4, 5, 6, 7, 9], split_error: '' };
  assert.equal(isRange(null), false);
  assert.equal(isRange(SORTED), false);
  assert.equal(isRange(page_range), true);

  const sorted = hint(page_range);
  assert.equal(sorted.kind, 'sorted');
  assert.equal(sorted.title, 'Die KI hat den Bereich sortiert (6 Seiten): 3 Seiten umsortiert, 3 Seiten gedreht');
  assert.match(sorted.text, /^Die Trennstellen sind im Bereich neu vorgeschlagen worden, außerhalb ist alles geblieben\./);

  // The sort stands, only the split points in the range are missing
  const withoutSplit = hint({ ...page_range, split_error: 'Die Anthropic-API ist nicht erreichbar.' });
  assert.equal(withoutSplit.kind, 'sorted');
  assert.match(withoutSplit.text, /konnte die KI danach nicht vorschlagen: Die Anthropic-API ist nicht erreichbar\. Dort bitte von Hand trennen/);

  const same = hint({ running: false, page_range: [3, 4], before: [], moved: [], rotated: [], unchanged: true, error: '' });
  assert.equal(same.title, 'Die Seiten des Bereichs liegen schon in Lesereihenfolge');

  assert.equal(stepTitle(SORTED), 'Seiten sortieren (KI)');
  assert.equal(stepTitle(SORTED, true), 'Seiten sortiert (KI)');
  assert.equal(stepTitle(page_range), 'Bereich sortieren (KI)');
  assert.equal(stepTitle(page_range, true), 'Bereich sortiert (KI)');
  assert.equal(progressText({ done: 2, total: 6 }, 'm', true), 'Seite 2 von 6 des markierten Bereichs gelesen · Modell m. Danach bestimmt die KI die Reihenfolge.');
});
