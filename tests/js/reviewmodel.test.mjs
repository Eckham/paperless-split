import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  confirmHint,
  rotate,
  groupPages,
  isUncertain,
  metrics,
  switchOff,
  toggleRemoved,
  movePage,
  setCrop,
  setTitle,
  cut,
  moveToEnd,
  moveBefore,
  toInput,
} from '../../app/static/js/reviewmodel.js';
import './locales.mjs';
import { setLanguage } from '../../app/static/js/i18n.js';

// The assertions below check the German texts
setLanguage('de');

// Shorthand: '1* 2 | 3 4' = document A with pages 1, 2 and document B with 3, 4
function batch(text, title = {}) {
  const pages = [];
  text.split('|').forEach((side) => {
    side.trim().split(/\s+/).forEach((id, k) => {
      const no = Number(id);
      pages.push({ id: no, rotation: 0, removed: false, removed_reason: '', doc_start: k === 0, title: k === 0 ? title[no] || '' : '', excluded: false, ai: null });
    });
  });
  return pages;
}

function form(pages) {
  return groupPages(pages).map((g) => g.map((s) => s.id).join(' ')).join(' | ');
}

function titleOf(pages) {
  return Object.fromEntries(pages.filter((s) => s.doc_start && s.title).map((s) => [s.id, s.title]));
}

test('grouping: the first page always starts', () => {
  const pages = batch('1 2 | 3');
  pages[0].doc_start = false;
  assert.equal(form(pages), '1 2 | 3');
});

test('split and join again', () => {
  const start = batch('1 2 3', { 1: 'A' });
  const separated = cut(start, 3);
  assert.equal(form(separated), '1 2 | 3');
  assert.equal(form(cut(separated, 3)), '1 2 3');
  assert.equal(form(start), '1 2 3', 'die Ausgangsliste bleibt unverändert');
  assert.equal(cut(start, 1), start, 'vor der ersten Seite gibt es keine Trennstelle');
});

test('joining discards title and exclusion of the second document', () => {
  const start = switchOff(batch('1 | 2 3', { 1: 'A', 2: 'B' }), 2);
  const connected = cut(start, 2);
  assert.equal(form(connected), '1 2 3');
  assert.deepEqual(titleOf(connected), { 1: 'A' });
  assert.equal(connected[1].excluded, false);
});

test('an uncertain spot counts as checked after confirming or splitting', () => {
  const start = batch('1 2 3');
  start[1].ai = { confidence: 'medium', reason: 'Anlage', ok: false };
  start[2].ai = { confidence: 'high', reason: 'Briefkopf', ok: false };
  assert.ok(isUncertain(start[1]));
  assert.ok(!isUncertain(start[2]));
  assert.equal(metrics(start).uncertain, 1);
  assert.equal(metrics(confirmHint(start, 2)).uncertain, 0);
  assert.equal(metrics(cut(start, 2)).uncertain, 0);
});

test('rotate in 90-degree steps', () => {
  let pages = batch('1');
  for (const expected of [90, 180, 270, 0]) {
    pages = rotate(pages, 1);
    assert.equal(pages[0].rotation, expected);
  }
});

test('delete and restore', () => {
  const deleted = toggleRemoved(batch('1 2'), 2);
  assert.deepEqual([deleted[1].removed, deleted[1].removed_reason], [true, 'manual']);
  const prev = toggleRemoved(deleted, 2);
  assert.deepEqual([prev[1].removed, prev[1].removed_reason], [false, '']);
});

test('moving within the same document swaps places, the title stays with the document', () => {
  const start = batch('1 2 3 | 4', { 1: 'A', 4: 'B' });
  assert.equal(form(movePage(start, 2, 1)), '1 3 2 | 4');
  const front = movePage(start, 2, -1);
  assert.equal(form(front), '2 1 3 | 4');
  assert.deepEqual(titleOf(front), { 2: 'A', 4: 'B' });
});

test('moving across a document boundary changes the document', () => {
  const start = batch('1 2 | 3 4', { 1: 'A', 3: 'B' });
  const toFront = movePage(start, 3, -1);
  assert.equal(form(toFront), '1 2 3 | 4');
  assert.deepEqual(titleOf(toFront), { 1: 'A', 4: 'B' });
  const toBack = movePage(start, 2, 1);
  assert.equal(form(toBack), '1 | 2 3 4');
  assert.deepEqual(titleOf(toBack), { 1: 'A', 2: 'B' });
});

test('moving: a one-page document merges into its neighbour', () => {
  const start = batch('1 | 2 | 3', { 1: 'A', 2: 'B', 3: 'C' });
  const forward = movePage(start, 2, -1);
  assert.equal(form(forward), '1 2 | 3');
  assert.deepEqual(titleOf(forward), { 1: 'A', 3: 'C' });
  const behind = movePage(start, 2, 1);
  assert.equal(form(behind), '1 | 2 3');
  assert.deepEqual(titleOf(behind), { 1: 'A', 2: 'C' });
});

test('moving at the edge of the batch changes nothing', () => {
  const start = batch('1 2');
  assert.equal(movePage(start, 1, -1), start);
  assert.equal(movePage(start, 2, 1), start);
});

test('drag before a page in another document', () => {
  const start = batch('1 2 | 3 4 | 5', { 1: 'A', 3: 'B', 5: 'C' });
  const mid = moveBefore(start, 1, 4);
  assert.equal(form(mid), '2 | 3 1 4 | 5');
  assert.deepEqual(titleOf(mid), { 2: 'A', 3: 'B', 5: 'C' });
  const toStart = moveBefore(start, 5, 3);
  assert.equal(form(toStart), '1 2 | 5 3 4', 'das einseitige Dokument C verschwindet');
  assert.deepEqual(titleOf(toStart), { 1: 'A', 5: 'B' });
});

test('drag to the start of the batch', () => {
  const start = batch('1 2 | 3', { 1: 'A', 3: 'B' });
  const fresh = moveBefore(start, 3, 1);
  assert.equal(form(fresh), '3 1 2');
  assert.deepEqual(titleOf(fresh), { 3: 'A' });
});

test('drag to the end of a document', () => {
  const start = batch('1 2 | 3 4 | 5', { 1: 'A', 3: 'B', 5: 'C' });
  assert.equal(form(moveToEnd(start, 1, 3)), '2 | 3 4 1 | 5');
  assert.equal(form(moveToEnd(start, 5, 1)), '1 2 5 | 3 4');
  const ownDoc = moveToEnd(start, 3, 3);
  assert.equal(form(ownDoc), '1 2 | 4 3 | 5');
  assert.deepEqual(titleOf(ownDoc), { 1: 'A', 4: 'B', 5: 'C' });
  assert.equal(moveToEnd(start, 5, 5), start, 'einzige Seite ihres Dokuments');
});

test('metrics only count what is imported', () => {
  let pages = batch('1 2 | 3 | 4 5', { 1: 'A' });
  pages = toggleRemoved(pages, 2);
  pages = toggleRemoved(pages, 3); // document 2 has no page left
  pages = switchOff(pages, 4); // document 3 is excluded
  assert.deepEqual(metrics(pages), { documents: 1, pages: 1, deleted: 2, uncertain: 0 });
});

test('payload for the API', () => {
  let pages = batch('1 2 | 3', { 1: 'A', 3: 'B' });
  pages[1].ai = { confidence: 'low', reason: 'x', ok: true };
  pages = setTitle(toggleRemoved(rotate(pages, 2), 2), 3, 'C');
  assert.deepEqual(toInput(pages), [
    { id: 1, rotation: 0, removed: false, removed_reason: '', doc_start: true, title: 'A', excluded: false, ai_ok: false, crop: null, deskew: true, contrast: 'white' },
    { id: 2, rotation: 90, removed: true, removed_reason: 'manual', doc_start: false, title: '', excluded: false, ai_ok: true, crop: null, deskew: true, contrast: 'white' },
    { id: 3, rotation: 0, removed: false, removed_reason: '', doc_start: true, title: 'C', excluded: false, ai_ok: false, crop: null, deskew: true, contrast: 'white' },
  ]);
});

test('set, remove and save a crop', () => {
  const pages = [{ id: 1, doc_start: true }, { id: 2 }];
  const withScanner = setCrop(pages, 2, [0.1, 0.2, 0.6, 0.9]);
  assert.deepEqual(withScanner[1].crop, [0.1, 0.2, 0.6, 0.9]);
  assert.equal(pages[1].crop, undefined); // the list passed in stays as it was (undo)
  assert.deepEqual(toInput(withScanner).map((s) => s.crop), [null, [0.1, 0.2, 0.6, 0.9]]);
  assert.equal(setCrop(withScanner, 2, null)[1].crop, null);
});

import * as model from '../../app/static/js/reviewmodel.js';

test('switch deskewing per page, image kind and saved shape', () => {
  const pages = model.normalize([
    { id: 1, doc_start: true, skew: 0.9, deskew: true },
    { id: 2, skew: 0 },
    { id: 3, skew: -1.2, deskew: false },
  ]);
  assert.equal(model.isDeskewed(pages[0]), true);
  assert.equal(model.isDeskewed(pages[1]), false);
  assert.equal(model.isDeskewed(pages[2]), false);
  assert.deepEqual(pages.map((s) => model.imageKind(s, 'large')), ['large', 'large', 'large_raw']);
  assert.equal(model.imageKind(pages[2], 'thumb'), 'thumb_raw');

  const excluded = model.toggleDeskew(pages, 1);
  assert.equal(excluded[0].deskew, false);
  assert.equal(pages[0].deskew, true, 'die alte Liste bleibt (Rückgängig)');
  assert.equal(model.toggleDeskew(excluded, 1)[0].deskew, true);
  assert.equal(model.toggleDeskew(pages, 2), pages, 'eine gerade Seite hat nichts zu schalten');
  assert.equal(model.toggleDeskew(pages, 99), pages);

  // Moving and rotating keep the values
  const shifted = model.rotate(model.movePage(excluded, 1, 1), 1);
  const cropOne = shifted.find((s) => s.id === 1);
  assert.deepEqual([cropOne.skew, cropOne.deskew, cropOne.rotation], [0.9, false, 90]);

  assert.deepEqual(model.toInput(excluded).map((s) => s.deskew), [false, true, false]);
  // Batches from before the feature do not know the field: counts as "deskew"
  assert.equal(model.toInput([{ id: 5 }])[0].deskew, true);
});

test('contrast: faint pages can be switched per page, the measurements stay', () => {
  const faint = { black: 140, paper: [252, 242, 212], white: [238, 222, 183] };
  const pages = model.normalize([
    { id: 1, doc_start: true, faint, contrast: 'white' },
    { id: 2, faint: null },
    { id: 3, faint },
  ]);

  const color = model.setContrast(pages, 1, 'paper');
  assert.equal(color[0].contrast, 'paper');
  assert.equal(pages[0].contrast, 'white', 'die alte Liste bleibt (Rückgängig)');
  assert.equal(model.setContrast(pages, 1, 'white'), pages, 'dieselbe Art ändert nichts');
  assert.equal(model.setContrast(pages, 1, 'bunt'), pages);
  assert.equal(model.setContrast(pages, 2, 'off'), pages, 'eine kräftig gedruckte Seite hat nichts zu wählen');
  assert.equal(model.setContrast(pages, 99, 'off'), pages);

  // K key: white, paper colour, off and round again; without a value white applies
  let listing = pages;
  const sequence = [];
  for (let i = 0; i < 3; i += 1) {
    listing = model.toggleContrast(listing, 3);
    sequence.push(listing[2].contrast);
  }
  assert.deepEqual(sequence, ['paper', 'off', 'white']);
  assert.equal(model.toggleContrast(pages, 2), pages);

  // Moving and rotating keep the values
  const shifted = model.rotate(model.movePage(color, 1, 1), 1);
  const cropOne = shifted.find((s) => s.id === 1);
  assert.deepEqual([cropOne.faint, cropOne.contrast, cropOne.rotation], [faint, 'paper', 90]);

  assert.deepEqual(model.toInput(color).map((s) => s.contrast), ['paper', 'white', 'white']);
  // Batches from before the feature do not know the field: counts as the default
  assert.equal(model.toInput([{ id: 5 }])[0].contrast, 'white');
});
