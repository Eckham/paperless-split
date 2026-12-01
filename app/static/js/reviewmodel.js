// Review model: pure functions on the page list of a batch. No DOM, so that they can be tested with node --test.
//
// A page: { id, rotation, removed, removed_reason, doc_start, title, excluded, ai: { confidence, reason, ok } | null,
//           dark_ratio, crop, skew, deskew, faint, contrast }
// crop is the crop [left, top, right, bottom] in fractions of the page, or null (see cropmodel.js).
// skew is the measured skew in degrees (0 = not skewed), deskew says whether the page is deskewed.
// faint holds the measurements of a page with faint print, or null; contrast the chosen kind of enhancement
// (see contrastmodel.js).
// The order of the list is the reading order. A page with doc_start = true starts a document and carries its
// title and the exclusion from the import (excluded). The first page always starts a document.
// All functions return a new list and leave the given one unchanged (the basis for undo).

import * as contrast from './contrastmodel.js';

const NO_START = { doc_start: false, title: '', excluded: false };

function startFields(page) {
  return { doc_start: true, title: page.title || '', excluded: !!page.excluded };
}

function isStart(pages, i) {
  return i === 0 || !!pages[i].doc_start;
}

function index(pages, id) {
  return pages.findIndex((s) => s.id === id);
}

function checked_at(page) {
  return page.ai ? { ...page, ai: { ...page.ai, ok: true } } : page;
}

function change(pages, id, fn) {
  return pages.map((s) => (s.id === id ? fn(s) : s));
}

/** Establishes the basic rules: the first page starts, only start pages carry title and exclusion. */
export function normalize(pages) {
  return pages.map((s, i) => (isStart(pages, i) ? { ...s, doc_start: true, title: s.title || '', excluded: !!s.excluded } : { ...s, ...NO_START }));
}

export function groupPages(pages) {
  const groups = [];
  pages.forEach((s, i) => {
    if (isStart(pages, i)) groups.push([]);
    groups[groups.length - 1].push(s);
  });
  return groups;
}

export function isUncertain(page) {
  return !!(page.ai && page.ai.confidence !== 'high' && !page.ai.ok);
}

/** Sets or removes the split point before a page. The spot counts as checked afterwards. */
export function cut(pages, id) {
  const i = index(pages, id);
  if (i <= 0) return pages;
  return normalize(change(pages, id, (s) => ({ ...checked_at(s), doc_start: !s.doc_start, excluded: false })));
}

/** Confirms the AI's hint at this spot without changing anything. */
export function confirmHint(pages, id) {
  return change(pages, id, checked_at);
}

export function rotate(pages, id) {
  return change(pages, id, (s) => ({ ...s, rotation: ((s.rotation || 0) + 90) % 360 }));
}

export function toggleRemoved(pages, id) {
  return change(pages, id, (s) => (s.removed ? { ...s, removed: false, removed_reason: '' } : { ...s, removed: true, removed_reason: 'manual' }));
}

/** Switches the deskewing of a page scanned at an angle off or back on. */
export function toggleDeskew(pages, id) {
  const page = pages.find((s) => s.id === id);
  if (!page || !page.skew) return pages;
  return change(pages, id, (s) => ({ ...s, deskew: s.deskew === false }));
}

/** Is the page shown and imported deskewed? */
export function isDeskewed(page) {
  return !!page.skew && page.deskew !== false;
}

/**
 * Image kind for a page: the preview images (thumb, large) show skewed pages deskewed. If deskewing is
 * switched off, there is the page as it came from the scanner next to them (thumb_raw, large_raw).
 */
export function imageKind(page, kind) {
  return page.skew && page.deskew === false ? `${kind}_raw` : kind;
}

/** Chooses for a faint page how its contrast is enhanced: 'white', 'paper' or 'off'. */
export function setContrast(pages, id, kind) {
  const page = pages.find((s) => s.id === id);
  if (!page || !page.faint || !contrast.KINDS.includes(kind) || contrast.kind(page) === kind) return pages;
  return change(pages, id, (s) => ({ ...s, contrast: kind }));
}

/** Switches the contrast of a faint page on: white, paper colour, off and round again. */
export function toggleContrast(pages, id) {
  const page = pages.find((s) => s.id === id);
  return page ? setContrast(pages, id, contrast.nextKind(contrast.kind(page))) : pages;
}

export function setTitle(pages, id, title) {
  return change(pages, id, (s) => ({ ...s, title }));
}

export function switchOff(pages, id) {
  return change(pages, id, (s) => ({ ...s, excluded: !s.excluded }));
}

// Takes a page out of the list. If it starts a document with further pages, the next page inherits the start.
function takeOut(pages, i) {
  const rest = pages.map((s) => ({ ...s }));
  const [page] = rest.splice(i, 1);
  if (isStart(pages, i) && i < rest.length && !rest[i].doc_start) {
    Object.assign(rest[i], startFields(page));
  }
  return { page: { ...page, ...NO_START }, rest };
}

/**
 * Moves a page by one position (direction -1 forward, +1 backward).
 * Within a document two pages swap places. At a document boundary the page moves into the neighbouring
 * document instead: forward to the end of the previous one, backward to the beginning of the next.
 */
export function movePage(pages, id, direction) {
  const i = index(pages, id);
  const j = i + direction;
  if (i < 0 || j < 0 || j >= pages.length) return pages;
  const fresh = pages.map((s) => ({ ...s }));

  if (direction < 0 && isStart(pages, i)) {
    // first page of a document: moves to the end of the previous one, the position stays
    if (i + 1 < fresh.length && !fresh[i + 1].doc_start) Object.assign(fresh[i + 1], startFields(fresh[i]));
    Object.assign(fresh[i], NO_START);
    return normalize(fresh);
  }
  if (direction > 0 && isStart(pages, j)) {
    // last page of a document: becomes the first page of the next one, the position stays
    // (a one-page document merges into the next one)
    const inherit = startFields(fresh[j]);
    Object.assign(fresh[j], NO_START);
    Object.assign(fresh[i], inherit);
    return normalize(fresh);
  }
  // swap within the same document: start, title and exclusion stay with the position
  const [a, b] = [fresh[i], fresh[j]];
  const [startA, startB] = [{ doc_start: a.doc_start, title: a.title, excluded: a.excluded }, { doc_start: b.doc_start, title: b.title, excluded: b.excluded }];
  fresh[i] = { ...b, ...startA };
  fresh[j] = { ...a, ...startB };
  return normalize(fresh);
}

/** Drags a page before another one, into its document. Before a first page it becomes the first page itself. */
export function moveBefore(pages, id, targetId) {
  const i = index(pages, id);
  if (i < 0 || id === targetId || index(pages, targetId) < 0) return pages;
  const { page, rest } = takeOut(pages, i);
  const j = index(rest, targetId);
  if (rest[j].doc_start || j === 0) {
    Object.assign(page, startFields(rest[j]));
    Object.assign(rest[j], NO_START);
  }
  rest.splice(j, 0, page);
  return normalize(rest);
}

/** Drags a page to the end of the document that starts with the page docStartId. */
export function moveToEnd(pages, id, docStartId) {
  const i = index(pages, id);
  const group = groupPages(pages).find((g) => g[0].id === docStartId);
  if (i < 0 || !group) return pages;
  const remaining = group.filter((s) => s.id !== id);
  if (!remaining.length) return pages; // only page of its document: nothing to do
  const lastId = remaining[remaining.length - 1].id;
  const { page, rest } = takeOut(pages, i);
  rest.splice(index(rest, lastId) + 1, 0, page);
  return normalize(rest);
}

/** Numbers for the header: what would be imported, what is deleted, how many spots are still uncertain. */
export function metrics(pages) {
  const valid = groupPages(pages).filter((g) => !g[0].excluded && g.some((s) => !s.removed));
  return {
    documents: valid.length,
    pages: valid.reduce((n, g) => n + g.filter((s) => !s.removed).length, 0),
    deleted: pages.filter((s) => s.removed).length,
    uncertain: pages.filter((s, i) => i > 0 && !s.removed && isUncertain(s)).length,
  };
}

/** Shape in which the interface saves the review state (PUT /api/batches/{id}/review). */
/** Sets or removes (null) the crop of a page. */
export function setCrop(pages, id, crop) {
  return change(pages, id, (s) => ({ ...s, crop: crop || null }));
}

export function toInput(pages) {
  return normalize(pages).map((s) => ({
    id: s.id,
    rotation: s.rotation || 0,
    removed: !!s.removed,
    removed_reason: s.removed ? s.removed_reason || '' : '',
    doc_start: !!s.doc_start,
    title: (s.title || '').slice(0, 200),
    excluded: !!s.excluded,
    ai_ok: !!(s.ai && s.ai.ok),
    crop: s.crop || null,
    deskew: s.deskew !== false,
    contrast: contrast.kind(s),
  }));
}
