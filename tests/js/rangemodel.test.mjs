import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  fromPage, job, toPage, holds, bounds, hint, isWholeBatch, confirmation, sortable, divideQuestion, divideHint, between,
} from '../../app/static/js/rangemodel.js';
import './locales.mjs';
import { setLanguage } from '../../app/static/js/i18n.js';

// The assertions below check the German texts
setLanguage('de');

// Six pages in this order; page 2 is deleted
const PAGES = [{ id: 5 }, { id: 2, removed: true }, { id: 1 }, { id: 3 }, { id: 4 }, { id: 6 }];

test('bounds follow the current order, not the page numbers', () => {
  assert.equal(bounds(PAGES, null), null);
  assert.deepEqual(bounds(PAGES, { from_page: 2, to_page: 3 }), { from_page: 1, to_page: 3 });
  assert.deepEqual(bounds(PAGES, { from_page: 3, to_page: 2 }), { from_page: 1, to_page: 3 });
  assert.equal(bounds(PAGES, { from_page: 2, to_page: 99 }), null);
  assert.equal(holds(PAGES, { from_page: 2, to_page: 3 }, 1), true);
  assert.equal(holds(PAGES, { from_page: 2, to_page: 3 }, 5), false);
  assert.equal(holds(PAGES, null, 1), false);
});

test('"From this page" and "Up to this page"', () => {
  // without a range: to the end or from the start of the batch
  assert.deepEqual(fromPage(PAGES, null, 1), { from_page: 1, to_page: 6 });
  assert.deepEqual(toPage(PAGES, null, 1), { from_page: 5, to_page: 1 });
  // the other end stays as long as it is on the right side
  assert.deepEqual(toPage(PAGES, { from_page: 1, to_page: 6 }, 4), { from_page: 1, to_page: 4 });
  assert.deepEqual(fromPage(PAGES, { from_page: 1, to_page: 4 }, 3), { from_page: 3, to_page: 4 });
  // if the new end is before the start, the range begins at the start of the batch again
  assert.deepEqual(toPage(PAGES, { from_page: 3, to_page: 4 }, 2), { from_page: 5, to_page: 2 });
  assert.deepEqual(fromPage(PAGES, { from_page: 5, to_page: 2 }, 4), { from_page: 4, to_page: 6 });
  assert.deepEqual(between(PAGES, 4, 1), { from_page: 4, to_page: 1 });
  assert.equal(between(PAGES, 4, 99), null);
});

test('sortable from two pages that are not deleted', () => {
  assert.equal(sortable(PAGES, { from_page: 5, to_page: 2 }), false);
  assert.equal(sortable(PAGES, { from_page: 5, to_page: 1 }), true);
  assert.equal(sortable(PAGES, null), false);
});

test('request to the server', () => {
  assert.equal(job(PAGES, null), null);
  assert.deepEqual(job(PAGES, { from_page: 3, to_page: 2 }), { from_page: 2, to_page: 3 });
  // the whole batch is not a range
  assert.equal(isWholeBatch(PAGES, { from_page: 6, to_page: 5 }), true);
  assert.equal(job(PAGES, { from_page: 6, to_page: 5 }), null);
});

test('message above the page list', () => {
  assert.equal(hint(PAGES, null), null);
  const state = hint(PAGES, { from_page: 2, to_page: 4 });
  assert.equal(state.title, 'Bereich markiert: Seite 2 bis Seite 4 (4 Seiten)');
  assert.match(state.text, /ordnet und dreht nur diese Seiten/);
  assert.match(hint(PAGES, { from_page: 5, to_page: 2 }).text, /mindestens zwei Seiten/);
  assert.match(hint(PAGES, { from_page: 5, to_page: 6 }).text, /ganze Stapel/);
  assert.equal(hint(PAGES, { from_page: 1, to_page: 1 }).title, 'Bereich markiert: Seite 1 bis Seite 1 (1 Seite)');
  assert.match(confirmation(PAGES, { from_page: 2, to_page: 4 }), /^Die KI bringt die 4 markierten Seiten \(Seite 2 bis Seite 4\)/);
  assert.match(confirmation(PAGES, { from_page: 2, to_page: 4 }), /außerhalb bleibt alles, wie es ist/);
});

test('confirmation before dividing and message afterwards', () => {
  const preview = { name: 'Ordner 2019 (Teil 2)', staying: 4, moving: 2 };
  const question = divideQuestion(4, preview, false);
  assert.equal(question.title, 'Stapel vor Seite 4 teilen?');
  assert.equal(question.text, '4 Seiten davor bleiben in diesem Stapel. 2 Seiten ab Seite 4 werden der neue Stapel „Ordner 2019 (Teil 2)“. Er steht danach in der Stapelübersicht in der Prüfung.');
  assert.equal(question.warning, 'Das Teilen lässt sich nicht zurücknehmen.');
  assert.equal(question.warningExtra, '');
  assert.match(divideQuestion(4, preview, true).warningExtra, /KI-Sortierung .* nicht mehr zurücknehmen/);
  assert.match(divideQuestion(6, { name: 'X (Teil 2)', staying: 1, moving: 1 }, false).text, /^1 Seite davor bleibt in diesem Stapel\. 1 Seite ab Seite 6 wird der neue Stapel/);

  assert.equal(divideHint(4, preview).title, 'Der Stapel ist geteilt');
  assert.match(divideHint(4, preview).text, /^Die 2 Seiten ab Seite 4 liegen jetzt im Stapel „Ordner 2019 \(Teil 2\)“/);
  assert.match(divideHint(6, { name: 'X (Teil 2)', staying: 5, moving: 1 }).text, /^Seite 6 liegt jetzt im Stapel/);
});
